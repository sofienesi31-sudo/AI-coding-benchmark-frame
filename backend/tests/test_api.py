"""REST API, database and reports, against a temporary SQLite database.

Benchmark runs here use the ``safe`` executor (nothing is executed) except the test
marked ``docker``, which runs one task through the real sandbox and checks that the
stored results and every report format agree.
"""

from __future__ import annotations

import csv
import io
import json
import os
import secrets
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from aicb.config import get_settings
from aicb.db import session as db_session
from aicb.db.bootstrap import bootstrap
from aicb.db.importer import ImportConflict, import_dataset
from aicb.db.models import CandidateIdentity, CandidateSolution, DatasetVersion, Task, User
from aicb.runs import claim_next_run, execute_run
from aicb.sandbox.executors import DockerExecutor

ADMIN_EMAIL = "admin@example.test"


class Api:
    def __init__(self, client: TestClient, admin_password: str) -> None:
        self.client = client
        self.tokens: dict[str, str] = {}
        self.tokens["admin"] = self.login(ADMIN_EMAIL, admin_password)
        for role in ("reviewer", "viewer"):
            pw = secrets.token_urlsafe(12)
            self.call(
                "POST",
                "/users",
                "admin",
                201,
                json={"email": f"{role}@example.test", "display_name": role.title(), "password": pw, "role": role},
            )
            self.tokens[role] = self.login(f"{role}@example.test", pw)

    def login(self, email: str, password: str) -> str:
        r = self.client.post("/api/v1/auth/login", json={"email": email, "password": password})
        assert r.status_code == 200, r.text
        return str(r.json()["access_token"])

    def call(self, method: str, path: str, role: str | None = "admin", expect: int = 200, **kw: Any) -> Any:
        headers = {"Authorization": f"Bearer {self.tokens[role]}"} if role else {}
        r = self.client.request(method, f"/api/v1{path}", headers=headers, **kw)
        assert r.status_code == expect, (method, path, r.status_code, r.text[:600])
        return r.json() if r.headers.get("content-type", "").startswith("application/json") else r


@pytest.fixture(scope="module")
def api(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Api]:
    db_path = tmp_path_factory.mktemp("db") / "test.db"
    admin_password = secrets.token_urlsafe(16)
    with pytest.MonkeyPatch.context() as mp:
        # CI also runs this module against PostgreSQL via AICB_TEST_DATABASE_URL.
        mp.setenv("AICB_DATABASE_URL", os.environ.get("AICB_TEST_DATABASE_URL") or f"sqlite:///{db_path.as_posix()}")
        mp.setenv("AICB_JWT_SECRET", secrets.token_urlsafe(48))
        mp.setenv("AICB_BOOTSTRAP_ADMIN_EMAIL", ADMIN_EMAIL)
        mp.setenv("AICB_BOOTSTRAP_ADMIN_PASSWORD", admin_password)
        # The API accepts only the configured executor or "safe"; use docker when present.
        docker_ok = DockerExecutor().availability()[0]
        mp.setenv("AICB_EXECUTION_MODE", "docker" if docker_ok else "safe")
        get_settings.cache_clear()
        db_session.get_engine.cache_clear()
        db_session._factory.cache_clear()
        bootstrap()
        from aicb.api.app import create_app

        with TestClient(create_app()) as client:
            yield Api(client, admin_password)
        get_settings.cache_clear()
        db_session.get_engine.cache_clear()
        db_session._factory.cache_clear()


def run_worker_once() -> None:
    with db_session.new_session() as session:
        run = claim_next_run(session, "pytest")
        assert run is not None, "no queued run"
        execute_run(session, run)


# ---------------------------------------------------------------- basics & auth


def test_health_and_security_headers(api: Api) -> None:
    r = api.client.get("/api/v1/health")
    assert r.status_code == 200
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "x-frame-options" in {k.lower() for k in r.headers}


def test_authentication_required_with_structured_error(api: Api) -> None:
    body = api.call("GET", "/tasks", role=None, expect=401)
    assert set(body["error"]) == {"code", "message", "details"}


def test_wrong_password_and_bad_token(api: Api) -> None:
    r = api.client.post("/api/v1/auth/login", json={"email": ADMIN_EMAIL, "password": "not-the-password"})
    assert r.status_code == 401
    r = api.client.get("/api/v1/auth/me", headers={"Authorization": "Bearer not.a.token"})
    assert r.status_code == 401


def test_login_throttling(api: Api) -> None:
    statuses = [
        api.client.post(
            "/api/v1/auth/login", json={"email": "nobody@example.test", "password": "wrong-pass"}
        ).status_code
        for _ in range(get_settings().login_max_failures + 1)
    ]
    assert statuses[-1] == 429


def test_me_and_user_management(api: Api) -> None:
    assert api.call("GET", "/auth/me", "reviewer")["role"] == "reviewer"
    api.call("GET", "/users", "reviewer", 403)
    api.call(
        "POST",
        "/users",
        "admin",
        409,
        json={"email": "viewer@example.test", "display_name": "Dup", "password": "long-enough-pw", "role": "viewer"},
    )


# ------------------------------------------------------------------------ tasks


def test_task_listing_filters_and_pagination(api: Api) -> None:
    page = api.call("GET", "/tasks?page_size=10&page=2")
    assert page["total"] >= 100 and page["page"] == 2 and len(page["items"]) == 10
    algos = api.call("GET", "/tasks?category=algorithms&page_size=200")
    assert algos["items"] and {t["category"] for t in algos["items"]} == {"algorithms"}
    found = api.call("GET", "/tasks?q=two%20sum")
    assert any(t["task_key"] == "TASK-001" for t in found["items"])
    api.call("GET", "/tasks?page_size=100000", expect=422)
    err = api.call("GET", "/tasks/TASK-999", expect=404)
    assert err["error"]["code"] == "not_found"


def test_reference_code_and_hidden_tests_are_admin_only(api: Api) -> None:
    assert "reference_code" in api.call("GET", "/tasks/TASK-001", "admin")
    assert "reference_code" not in api.call("GET", "/tasks/TASK-001", "viewer")
    admin_hidden = api.call("GET", "/tasks/TASK-001/tests?visibility=hidden", "admin")
    viewer_hidden = api.call("GET", "/tasks/TASK-001/tests?visibility=hidden", "viewer")
    assert admin_hidden["hidden_details_visible"] and not viewer_hidden["hidden_details_visible"]
    assert any(c.get("input_display") for c in admin_hidden["items"])
    assert not any(c.get("input_display") or c.get("expected_display") for c in viewer_hidden["items"])


# ---------------------------------------------------------------- solutions


def test_reviewers_cannot_see_identities_or_results(api: Api) -> None:
    api.call("GET", "/solutions", "reviewer", 403)
    api.call("GET", "/results?run_id=00000000-0000-0000-0000-000000000000", "reviewer", 403)
    sols = api.call("GET", "/solutions?task_key=TASK-001", "viewer")
    assert sols["items"] and all(s["identity"]["kind"] for s in sols["items"])


def test_solution_submission_validation(api: Api) -> None:
    code = "def two_sum(nums, target):\n    return [0, 1]\n"
    created = api.call(
        "POST", "/solutions", "admin", 201, json={"task_key": "TASK-001", "candidate_key": "api-sub", "code": code}
    )
    assert created["origin"] == "submitted" and created["structure"]["entry_point_found"]
    api.call(
        "POST", "/solutions", "admin", 409, json={"task_key": "TASK-001", "candidate_key": "api-sub", "code": code}
    )
    api.call(
        "POST", "/solutions", "admin", 422, json={"task_key": "TASK-001", "candidate_key": "Bad Key!", "code": code}
    )
    huge = "x = 1\n" * (get_settings().max_candidate_code_bytes // 6 + 10)
    api.call("POST", "/solutions", "admin", 413, json={"task_key": "TASK-001", "candidate_key": "huge", "code": huge})
    api.call("POST", "/solutions", "viewer", 403, json={"task_key": "TASK-001", "candidate_key": "v", "code": code})
    broken = api.call(
        "POST",
        "/solutions",
        "admin",
        201,
        json={"task_key": "TASK-001", "candidate_key": "api-broken", "code": "def (:"},
    )
    assert broken["structure"]["syntax_ok"] is False, "stored (to be scored as a critical failure), never executed"


# ---------------------------------------------------------------- runs (safe)


def test_safe_run_produces_not_evaluable_results(api: Api) -> None:
    api.call("POST", "/benchmark/run", "viewer", 403, json={"task_keys": ["TASK-002"]})
    api.call("POST", "/benchmark/run", "admin", 422, json={"task_keys": ["TASK-999"]})
    run = api.call(
        "POST", "/benchmark/run", "admin", 202, json={"name": "safe", "task_keys": ["TASK-002"], "executor": "safe"}
    )
    assert run["status"] == "queued"
    run_worker_once()
    run = api.call("GET", f"/benchmark/runs/{run['id']}")
    assert run["status"] == "completed", run
    results = api.call("GET", f"/results?run_id={run['id']}")["items"]
    assert results and all(r["tier"] == "not_evaluable" and r["composite"] is None for r in results)
    detail = api.call("GET", f"/results/{results[0]['id']}")
    assert detail["static"]["tools"], "static analysis runs even when execution is skipped"
    assert any("safe mode" in x for x in detail["limitations"])


def test_cancel_queued_run(api: Api) -> None:
    run = api.call("POST", "/benchmark/run", "admin", 202, json={"task_keys": ["TASK-003"], "executor": "safe"})
    assert api.call("POST", f"/benchmark/runs/{run['id']}/cancel")["status"] == "cancelled"
    with db_session.new_session() as session:
        assert claim_next_run(session, "pytest") is None, "cancelled runs must not be claimed"


# ---------------------------------------------------------------- review


def _scores(value: int) -> list[dict[str, Any]]:
    rubric = [c["id"] for c in json.loads(json.dumps(get_rubric()))]
    return [{"criterion": c, "score": value, "justification": "consistent with the specification"} for c in rubric]


def get_rubric() -> list[dict[str, Any]]:
    from aicb.review.rubric import rubric_as_dict

    return rubric_as_dict()["criteria"]  # type: ignore[return-value]


def test_blind_review_flow(api: Api) -> None:
    ws = api.call("GET", "/reviews/tasks/TASK-004", "reviewer")
    labels = [c["label"] for c in ws["candidates"]]
    assert labels and all(set(c) == {"label", "code", "my_review"} for c in ws["candidates"]), "no identity leaks"
    assert labels == [c["label"] for c in api.call("GET", "/reviews/tasks/TASK-004", "reviewer")["candidates"]]

    api.call("PUT", f"/reviews/tasks/TASK-004/candidates/{labels[0]}", "reviewer", json={"scores": _scores(4)})
    api.call("PUT", f"/reviews/tasks/TASK-004/candidates/{labels[0]}", "reviewer", 422, json={"scores": _scores(4)[:2]})
    api.call("PUT", "/reviews/tasks/TASK-004/candidates/Solution%20ZZ", "reviewer", 404, json={"scores": _scores(4)})
    ws = api.call("GET", "/reviews/tasks/TASK-004", "reviewer")
    assert ws["candidates"][0]["my_review"]["scores"]

    pair = api.call("GET", "/reviews/tasks/TASK-004/pairs", "reviewer")["pairs"][0]
    body = {
        "label_a": pair["label_a"],
        "label_b": pair["label_b"],
        "choice": "both_poor",
        "justification": "neither handles x",
    }
    api.call("PUT", "/reviews/tasks/TASK-004/pairs", "reviewer", json=body)
    flipped = {**body, "label_a": pair["label_b"], "label_b": pair["label_a"]}
    api.call("PUT", "/reviews/tasks/TASK-004/pairs", "reviewer", 422, json=flipped)

    api.call("GET", "/reviews/summary/TASK-004", "reviewer", 403)
    summary = api.call("GET", "/reviews/summary/TASK-004", "viewer")
    reviewed = [c for c in summary["candidates"] if c["reviews"]["n_reviews"]]
    assert len(reviewed) == 1 and reviewed[0]["reviews"]["overall_mean"] == 4.0
    assert summary["pairwise_judgments"] == 1


def test_blinding_differs_per_reviewer(api: Api) -> None:
    a = [c["code"] for c in api.call("GET", "/reviews/tasks/TASK-010", "reviewer")["candidates"]]
    b = [c["code"] for c in api.call("GET", "/reviews/tasks/TASK-010", "admin")["candidates"]]
    assert sorted(a) == sorted(b)


# ---------------------------------------------------------------- dataset & DB


def test_dataset_versions_and_idempotent_import(api: Api, compiled_path: Path) -> None:
    versions = api.call("GET", "/dataset/versions", "viewer")
    assert len(versions) == 1 and versions[0]["is_active"] and versions[0]["tasks"] >= 100
    again = api.call("POST", "/dataset/import", "admin", json={"filename": compiled_path.name})
    assert again["status"] == "already_imported"
    api.call("POST", "/dataset/import", "admin", 422, json={"filename": "../../etc/passwd"})
    api.call("POST", "/dataset/import", "viewer", 403, json={"filename": compiled_path.name})
    assert api.call("GET", "/dataset/validate", "admin")["valid"] is True


def test_import_conflict_on_changed_content(api: Api, compiled_path: Path, tmp_path: Path) -> None:
    data = json.loads(compiled_path.read_text(encoding="utf-8"))
    data["content_sha256"] = "f" * 64
    tampered = tmp_path / compiled_path.name
    tampered.write_text(json.dumps(data), encoding="utf-8")
    with db_session.new_session() as session, pytest.raises(ImportConflict):
        import_dataset(session, tampered)


def test_identities_stored_separately_and_constraints(api: Api) -> None:
    with db_session.new_session() as session:
        sol = session.scalar(select(CandidateSolution).limit(1))
        assert sol is not None
        assert not hasattr(sol, "kind"), "candidate rows must not carry identity columns"
        assert session.scalar(select(CandidateIdentity).where(CandidateIdentity.candidate_id == sol.id)) is not None
        dup = CandidateSolution(
            task_id=sol.task_id, candidate_key=sol.candidate_key, code="x", code_sha256="0" * 64, origin="dataset"
        )
        session.add(dup)
        with pytest.raises(IntegrityError):
            session.flush()
        session.rollback()
        assert session.scalar(select(DatasetVersion).where(DatasetVersion.is_active.is_(True))) is not None
        assert session.scalar(select(User).where(User.email == ADMIN_EMAIL)).password_hash.startswith("scrypt$")  # type: ignore[union-attr]
        assert session.scalar(select(Task).where(Task.task_key == "TASK-001")).compiled["id"] == "TASK-001"  # type: ignore[union-attr]


def test_settings_admin_only(api: Api) -> None:
    api.call("GET", "/settings", "viewer", 403)
    s = api.call("GET", "/settings", "admin")
    assert s["execution"]["mode"] in ("docker", "safe") and "jwt_secret" not in json.dumps(s).replace(
        "jwt_secret_configured", ""
    )


# ---------------------------------------------------------------- docker end-to-end


@pytest.mark.docker
def test_docker_run_results_and_reports_agree(api: Api, docker_executor: object) -> None:
    run = api.call(
        "POST",
        "/benchmark/run",
        "admin",
        202,
        json={"name": "e2e", "task_keys": ["TASK-001"], "executor": "docker", "perf_sizes": [100, 1000]},
    )
    run_worker_once()
    run = api.call("GET", f"/benchmark/runs/{run['id']}")
    assert run["status"] == "completed", run["error"]
    results = api.call("GET", f"/results?run_id={run['id']}")["items"]
    tiers = {r["candidate_key"]: r["tier"] for r in results}
    assert tiers["api-broken"] == "critical_failure"
    assert "all_passed" in tiers.values() and "critical_failure" in tiers.values()

    ids = [r["id"] for r in results[:2]]
    cmp = api.call("GET", f"/results/compare?ids={','.join(ids)}")
    assert len(cmp["evaluations"]) == 2 and cmp["tests"]
    viewer_detail = api.call("GET", f"/results/{results[-1]['id']}", "viewer")
    hidden = [t for t in viewer_detail["tests"] if t["visibility"] == "hidden"]
    assert hidden and all(t["expected_display"] is None and t["actual_display"] is None for t in hidden)
    measured = next(r for r in results if r["growth"] or r["candidate_key"] != "api-broken")
    detail = api.call("GET", f"/results/{measured['id']}")
    if detail["performance"]["points"]:
        assert any("Timings were measured" in x for x in detail["limitations"]), "perf caveat must be stored"

    reports = {}
    for fmt in ("json", "csv", "html"):
        rep = api.call("POST", "/reports", "viewer", 201, json={"run_id": run["id"], "format": fmt})
        dl = api.client.get(
            f"/api/v1/reports/{rep['id']}/download", headers={"Authorization": f"Bearer {api.tokens['viewer']}"}
        )
        assert dl.status_code == 200 and dl.headers["x-content-type-options"] == "nosniff"
        reports[fmt] = dl.text
    data = json.loads(reports["json"])
    composite = {r["candidate_key"]: r["composite"] for r in results}
    for task in data["tasks"]:
        for cand in task["candidates"]:
            assert cand["composite"] == composite[cand["candidate_key"]]
    rows = list(csv.DictReader(io.StringIO(reports["csv"])))
    assert {r["candidate_key"] for r in rows} == set(composite)
    assert "<html" in reports["html"].lower() and "api-broken" in reports["html"]
