"""Authentication primitives, configuration guards and executor configuration."""

from __future__ import annotations

import time

import jwt
import pytest

from aicb.auth import create_token, decode_token, hash_password, verify_password
from aicb.config import Settings, get_settings
from aicb.engine.evaluator import evaluate_candidate
from aicb.sandbox.executors import (
    SANDBOX_UID,
    DockerExecutor,
    SafeModeExecutor,
    UnsafeLocalExecutor,
    _cli_env,
    get_executor,
)
from tests.conftest import make_job

# --------------------------------------------------------------------------- auth


def test_password_hashing() -> None:
    stored = hash_password("correct horse battery")
    assert stored != "correct horse battery" and stored.startswith("scrypt$")
    assert verify_password("correct horse battery", stored)
    assert not verify_password("wrong", stored)
    assert hash_password("correct horse battery") != stored, "salted"
    with pytest.raises(ValueError):
        hash_password("short")


def test_token_roundtrip_and_tampering() -> None:
    token, ttl = create_token("user-1", "reviewer")
    claims = decode_token(token)
    assert claims["sub"] == "user-1" and claims["role"] == "reviewer" and ttl > 0
    with pytest.raises(jwt.PyJWTError):
        decode_token(token[:-2] + ("aa" if not token.endswith("aa") else "bb"))
    forged = jwt.encode({"sub": "user-1", "role": "admin", "exp": int(time.time()) + 60, "iat": 0}, "x" * 40, "HS256")
    with pytest.raises(jwt.PyJWTError):
        decode_token(forged)


def test_expired_token_rejected() -> None:
    expired = jwt.encode(
        {"sub": "u", "role": "admin", "exp": int(time.time()) - 10, "iat": int(time.time()) - 100},
        get_settings().effective_jwt_secret(),
        "HS256",
    )
    with pytest.raises(jwt.ExpiredSignatureError):
        decode_token(expired)


# ------------------------------------------------------------------------- config


def test_production_requires_strong_secret_and_refuses_unsafe_modes() -> None:
    with pytest.raises(ValueError):
        Settings(env="production", jwt_secret=None)
    strong = "s" * 48
    with pytest.raises(ValueError):
        Settings(env="production", jwt_secret=strong, execution_mode="unsafe-local")
    with pytest.raises(ValueError):
        Settings(env="production", jwt_secret=strong, cors_origins=["*"])
    Settings(env="production", jwt_secret=strong, execution_mode="docker")


# ---------------------------------------------------------------------- executors


def test_docker_command_applies_isolation_flags() -> None:
    cmd = DockerExecutor(Settings()).run_command("aicb-test")
    joined = " ".join(cmd)
    for flag in (
        "--network none",
        "--read-only",
        "--cap-drop ALL",
        "--security-opt no-new-privileges",
        f"--user {SANDBOX_UID}",
        "--pids-limit",
        "--memory",
        "--memory-swap",
        "--cpus",
        "--ipc none",
    ):
        assert flag in joined, flag
    assert "noexec" in joined and "/tmp" in joined
    assert not SANDBOX_UID.startswith("0:"), "sandbox must not run as root"
    assert "-e" not in cmd and "--env" not in cmd and "--env-file" not in cmd, "no environment is forwarded"
    assert "-v" not in cmd and "--volume" not in cmd and "--mount" not in cmd, "no host paths are mounted"


def test_cli_env_never_carries_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AICB_JWT_SECRET", "top-secret-value-that-must-not-leak")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "aws-secret")
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pw@db/aicb")
    env = _cli_env()
    assert "AICB_JWT_SECRET" not in env and "AWS_SECRET_ACCESS_KEY" not in env and "DATABASE_URL" not in env


def test_safe_mode_never_executes(tmp_path: object, tasks_by_id: dict) -> None:
    executor = SafeModeExecutor()
    assert executor.executes_code is False
    result = executor.execute(make_job("raise SystemExit('should never run')", [("t", [])]))
    assert result.status == "skipped" and result.harness is None
    ev = evaluate_candidate(tasks_by_id["TASK-001"], "def two_sum(nums, target):\n    return [0, 1]\n", "c", executor)
    assert ev.status == "skipped"
    assert ev.static.tools, "static analysis still runs in safe mode"
    assert all(t.status == "skipped" for t in ev.tests)


def test_unsafe_local_refused_in_production() -> None:
    with pytest.raises(RuntimeError):
        UnsafeLocalExecutor(Settings(env="production", jwt_secret="s" * 48))


def test_get_executor() -> None:
    assert get_executor("safe").name == "safe"
    assert get_executor("docker", Settings()).name == "docker"
    with pytest.raises(ValueError):
        get_executor("chroot")
