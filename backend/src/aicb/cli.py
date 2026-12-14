"""``aicb`` command line interface."""

from __future__ import annotations

import argparse
import json
import logging
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from aicb.config import HARNESS_DIR, get_settings


def _settings_paths() -> tuple[Path, Path]:
    dataset_dir = get_settings().dataset_dir
    return dataset_dir / "tasks", dataset_dir / "compiled"


def _select(specs: list, only: str | None) -> list:
    if not only:
        return specs
    wanted = {s.strip() for s in only.split(",") if s.strip()}
    return [s for s in specs if s.id in wanted or s.slug in wanted]


def cmd_dataset_validate(args: argparse.Namespace) -> int:
    from aicb.dataset.loader import load_task_specs
    from aicb.dataset.schema import FLAWED_KINDS

    tasks_dir, _ = _settings_paths()
    specs = load_task_specs(tasks_dir)
    by_cat: dict[str, int] = {}
    for s in specs:
        by_cat[f"{s.category}/{s.subcategory}"] = by_cat.get(f"{s.category}/{s.subcategory}", 0) + 1
    candidates = sum(len(s.candidates) for s in specs)
    flawed = sum(1 for s in specs for c in s.candidates if c.kind in FLAWED_KINDS)
    print(f"{len(specs)} tasks, {candidates} candidates ({flawed} deliberately flawed)")
    for key in sorted(by_cat):
        print(f"  {key:45s} {by_cat[key]}")
    return 0


def cmd_dataset_build(args: argparse.Namespace) -> int:
    from aicb.dataset.compiler import CompileError, compile_dataset
    from aicb.dataset.loader import load_task_specs
    from aicb.sandbox.executors import get_executor

    tasks_dir, compiled_dir = _settings_paths()
    specs = _select(load_task_specs(tasks_dir), args.only)
    executor = get_executor(args.executor)
    try:
        dataset = compile_dataset(specs, executor, args.version, workers=args.workers, progress=print)
    except CompileError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if args.only and not args.output:
        print(f"compiled {len(dataset.tasks)} task(s); not written (partial build, use --output)")
        return 0
    out = Path(args.output) if args.output else compiled_dir / f"dataset-v{args.version}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(dataset.model_dump(mode="json"), ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"wrote {out} ({dataset.build_info['test_case_count']} test cases, sha256 {dataset.content_sha256[:16]})")
    return 0


def cmd_dataset_verify(args: argparse.Namespace) -> int:
    """Check that the evaluator detects every deliberately flawed candidate."""
    from aicb.dataset.compiler import CompileError, compile_task
    from aicb.dataset.loader import load_task_specs
    from aicb.dataset.schema import FLAWED_KINDS
    from aicb.engine.evaluator import evaluate_candidate
    from aicb.sandbox.executors import get_executor

    tasks_dir, _ = _settings_paths()
    specs = _select(load_task_specs(tasks_dir), args.only)
    executor = get_executor(args.executor)
    problems: list[str] = []
    lines: list[str] = []

    def work(spec: Any) -> Any:
        try:
            task = compile_task(spec, executor)
        except CompileError as exc:
            problems.append(str(exc))
            return
        for cand in spec.candidates:
            ev = evaluate_candidate(task, cand.code, cand.key, executor, run_static=False, run_perf=False)
            passed, total = ev.counts.get("passed", 0), ev.counts.get("total", 0)
            failing = [t for t in ev.tests if t.status != "passed"]
            flawed = cand.kind in FLAWED_KINDS
            if flawed:
                ok = bool(failing)
            elif cand.kind == "inefficient":
                # Inefficient candidates must never be wrong; they may run out of time.
                ok = all(t.status == "timeout" for t in failing)
            else:
                ok = not failing
            first = f"{failing[0].test_id}: {failing[0].status} {failing[0].reason or ''}"[:110] if failing else ""
            lines.append(f"{'ok ' if ok else 'BAD'} {spec.id} {cand.key:22s} {cand.kind:22s} {passed}/{total} {first}")
            if not ok:
                problems.append(
                    f"{spec.id}/{cand.key} ({cand.kind}): "
                    + ("flawed candidate passed every test" if flawed else f"failed {first}")
                )

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        list(pool.map(work, specs))
    for line in sorted(lines):
        if args.verbose or line.startswith("BAD"):
            print(line)
    print(f"{len(lines)} candidates checked, {len(problems)} problem(s)")
    for p in problems:
        print("  -", p)
    return 1 if problems else 0


def cmd_sandbox_build(args: argparse.Namespace) -> int:
    settings = get_settings()
    cmd = [settings.docker_binary, "build", "-t", settings.sandbox_image, str(HARNESS_DIR)]
    print(" ".join(cmd))
    return subprocess.call(cmd)


def cmd_sandbox_check(args: argparse.Namespace) -> int:
    from aicb.sandbox.executors import get_executor

    executor = get_executor(args.executor)
    ok, detail = executor.availability()
    print(f"{executor.name}: {'available' if ok else 'UNAVAILABLE'} - {detail}")
    return 0 if ok else 1


def cmd_evaluate(args: argparse.Namespace) -> int:
    from aicb.dataset.loader import latest_compiled, load_compiled
    from aicb.engine.evaluator import evaluate_task
    from aicb.sandbox.executors import get_executor
    from aicb.scoring.scorer import ScoringConfig, score_task

    _, compiled_dir = _settings_paths()
    path = Path(args.dataset) if args.dataset else latest_compiled(compiled_dir)
    if path is None:
        print("no compiled dataset found; run `aicb dataset build`", file=sys.stderr)
        return 1
    dataset = load_compiled(path)
    task = next((t for t in dataset.tasks if t.id == args.task or t.slug == args.task), None)
    if task is None:
        print(f"task {args.task} not found", file=sys.stderr)
        return 1
    keys = set(args.candidates.split(",")) if args.candidates else None
    cands = [(c.key, c.code) for c in task.candidates if keys is None or c.key in keys]
    reference, results = evaluate_task(
        task,
        cands,
        get_executor(args.executor),
        run_perf=not args.no_perf,
        run_static=not args.no_static,
        progress=lambda m: print("evaluating", m, file=sys.stderr),
    )
    scored = score_task(task, reference, results, ScoringConfig())
    for row in scored:
        c = row.evaluation.counts
        print(
            f"#{row.rank} {row.evaluation.candidate_key:22s} tier={row.tier} "
            f"tests={c.get('passed', 0)}/{c.get('total', 0)} composite={row.composite}"
        )
        print(f"     {row.explanation}")
    if args.json:
        Path(args.json).write_text(
            json.dumps([r.model_dump(mode="json") for r in scored], indent=1, ensure_ascii=False), encoding="utf-8"
        )
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    uvicorn.run("aicb.api.app:create_app", factory=True, host=args.host, port=args.port, reload=False)
    return 0


def cmd_worker(args: argparse.Namespace) -> int:
    from aicb.worker import run_forever

    run_forever(once=args.once)
    return 0


def cmd_db_init(args: argparse.Namespace) -> int:
    from aicb.db.bootstrap import bootstrap

    summary = bootstrap(import_dataset_files=not args.no_dataset)
    print(json.dumps(summary, indent=1))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="aicb", description="AI Coding Benchmark & Automated Code Reviewer")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    ds = sub.add_parser("dataset", help="dataset tools").add_subparsers(dest="dataset_cmd", required=True)
    p = ds.add_parser("validate", help="validate task YAML files against the schema")
    p.set_defaults(func=cmd_dataset_validate)
    p = ds.add_parser("build", help="compile tasks into a versioned dataset (runs references in the sandbox)")
    p.add_argument("--version", default="1.0.0")
    p.add_argument("--only")
    p.add_argument("--output")
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--executor", choices=["docker", "unsafe-local"])
    p.set_defaults(func=cmd_dataset_build)
    p = ds.add_parser("verify-candidates", help="check flawed candidates are detected and correct ones pass")
    p.add_argument("--only")
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--executor", choices=["docker", "unsafe-local"])
    p.set_defaults(func=cmd_dataset_verify)

    sb = sub.add_parser("sandbox", help="sandbox tools").add_subparsers(dest="sandbox_cmd", required=True)
    p = sb.add_parser("build", help="build the sandbox image")
    p.set_defaults(func=cmd_sandbox_build)
    p = sb.add_parser("check", help="check executor availability")
    p.add_argument("--executor", choices=["docker", "safe", "unsafe-local"])
    p.set_defaults(func=cmd_sandbox_check)

    p = sub.add_parser("evaluate", help="evaluate the candidates of one task and print a ranking")
    p.add_argument("--task", required=True)
    p.add_argument("--candidates")
    p.add_argument("--dataset")
    p.add_argument("--executor", choices=["docker", "safe", "unsafe-local"])
    p.add_argument("--no-perf", action="store_true")
    p.add_argument("--no-static", action="store_true")
    p.add_argument("--json")
    p.set_defaults(func=cmd_evaluate)

    p = sub.add_parser("serve", help="run the API server")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("worker", help="run the benchmark worker")
    p.add_argument("--once", action="store_true", help="process queued runs and exit")
    p.set_defaults(func=cmd_worker)

    db = sub.add_parser("db", help="database tools").add_subparsers(dest="db_cmd", required=True)
    p = db.add_parser("init", help="create tables, bootstrap admin, import the compiled dataset")
    p.add_argument("--no-dataset", action="store_true")
    p.set_defaults(func=cmd_db_init)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING, format="%(levelname)s %(name)s: %(message)s"
    )
    return int(args.func(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
