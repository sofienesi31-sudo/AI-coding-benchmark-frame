"""Static analysis of candidate source with ruff, mypy, radon and bandit.

None of these tools imports or executes the analysed code: ruff, radon and bandit
parse it, mypy type-checks it. They run on the host against a temporary copy of the
source, with project configuration files ignored (``--isolated`` / an empty config) so
a planted config file cannot enable plugins.

Findings are *code-quality evidence*. They are stored and scored separately from
functional test results; a style warning is never treated as a functional failure.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from importlib import metadata
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from aicb.config import HARNESS_DIR, get_settings

Severity = Literal["error", "warning", "style", "info", "low", "medium", "high"]

# Ruff rule families: definite errors, likely bugs, everything else is style.
RUFF_ERROR_PREFIXES = ("E9", "F63", "F7", "F82", "PLE")
RUFF_WARNING_PREFIXES = ("B", "F811", "F841", "PLW", "RUF0")
RUFF_SELECT = "E,F,W,B,UP,SIM,C4,RET,PL,RUF"
CC_HIGH = 10


class StaticFinding(BaseModel):
    tool: str
    rule: str
    severity: Severity
    message: str
    line: int | None = None
    column: int | None = None


class StaticReport(BaseModel):
    findings: list[StaticFinding] = Field(default_factory=list)
    metrics: dict[str, Any] = Field(default_factory=dict)
    tools: dict[str, dict[str, Any]] = Field(default_factory=dict)

    def counts(self) -> dict[str, dict[str, int]]:
        out: dict[str, dict[str, int]] = {}
        for f in self.findings:
            out.setdefault(f.tool, {}).setdefault(f.severity, 0)
            out[f.tool][f.severity] += 1
        return out


def _version(dist: str) -> str:
    try:
        return metadata.version(dist)
    except metadata.PackageNotFoundError:
        return "unknown"


def _run(cmd: list[str], cwd: Path, timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
        check=False,
        env=_tool_env(),
    )


def _tool_env() -> dict[str, str]:
    import os

    keep = {"PATH", "SYSTEMROOT", "SystemRoot", "TEMP", "TMP", "HOME", "USERPROFILE", "LOCALAPPDATA"}
    env = {k: v for k, v in os.environ.items() if k in keep}
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _ruff(workdir: Path, timeout: float) -> tuple[list[StaticFinding], dict[str, Any]]:
    exe = shutil.which("ruff") or str(Path(sys.executable).parent / "ruff")
    proc = _run(
        [
            exe,
            "check",
            "--isolated",
            "--no-cache",
            "--output-format",
            "json",
            "--select",
            RUFF_SELECT,
            "--target-version",
            "py312",
            "candidate.py",
        ],
        workdir,
        timeout,
    )
    findings = []
    for item in json.loads(proc.stdout or "[]"):
        code = item.get("code") or "syntax"
        severity: Severity = "style"
        if code == "syntax" or code.startswith(RUFF_ERROR_PREFIXES):
            severity = "error"
        elif code.startswith(RUFF_WARNING_PREFIXES):
            severity = "warning"
        loc = item.get("location") or {}
        findings.append(
            StaticFinding(
                tool="ruff",
                rule=code,
                severity=severity,
                message=item.get("message", ""),
                line=loc.get("row"),
                column=loc.get("column"),
            )
        )
    return findings, {"status": "ok", "version": _version("ruff"), "rules": RUFF_SELECT}


def _mypy(workdir: Path, timeout: float) -> tuple[list[StaticFinding], dict[str, Any]]:
    (workdir / "mypy.ini").write_text("[mypy]\n", encoding="utf-8")
    proc = _run(
        [
            sys.executable,
            "-m",
            "mypy",
            "--config-file",
            "mypy.ini",
            "--no-incremental",
            "--cache-dir",
            str(workdir / ".mypy_cache"),
            "--ignore-missing-imports",
            "--check-untyped-defs",
            "--show-column-numbers",
            "--show-error-codes",
            "--no-error-summary",
            "--output",
            "json",
            "candidate.py",
        ],
        workdir,
        timeout,
    )
    findings = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        item = json.loads(line)
        if Path(item.get("file", "")).name != "candidate.py":
            continue
        severity: Severity = "error" if item.get("severity") == "error" else "info"
        findings.append(
            StaticFinding(
                tool="mypy",
                rule=item.get("code") or "mypy",
                severity=severity,
                message=item.get("message", ""),
                line=item.get("line"),
                column=(item.get("column") or 0) + 1,
            )
        )
    status = "ok" if proc.returncode in (0, 1) else "error"
    info: dict[str, Any] = {"status": status, "version": _version("mypy"), "flags": "--check-untyped-defs"}
    if status == "error":
        info["detail"] = (proc.stderr or proc.stdout)[-500:]
    return findings, info


def _bandit(workdir: Path, timeout: float) -> tuple[list[StaticFinding], dict[str, Any]]:
    proc = _run([sys.executable, "-m", "bandit", "-q", "-f", "json", "candidate.py"], workdir, timeout)
    data = json.loads(proc.stdout or "{}")
    findings = []
    for item in data.get("results", []):
        sev = str(item.get("issue_severity", "LOW")).lower()
        severity: Severity = sev if sev in ("low", "medium", "high") else "low"  # type: ignore[assignment]
        findings.append(
            StaticFinding(
                tool="bandit",
                rule=item.get("test_id", "B000"),
                severity=severity,
                message=f"{item.get('issue_text', '')} (confidence: {item.get('issue_confidence', '?').lower()})",
                line=item.get("line_number"),
                column=item.get("col_offset"),
            )
        )
    return findings, {"status": "ok", "version": _version("bandit")}


def _radon(source: str) -> tuple[list[StaticFinding], dict[str, Any], dict[str, Any]]:
    from radon.complexity import cc_rank, cc_visit
    from radon.metrics import h_visit, mi_visit
    from radon.raw import analyze

    blocks = cc_visit(source)
    raw = analyze(source)
    halstead = h_visit(source).total
    functions = [
        {
            "name": b.name,
            "type": type(b).__name__.lower(),
            "line": b.lineno,
            "complexity": b.complexity,
            "rank": cc_rank(b.complexity),
        }
        for b in blocks
    ]
    findings = [
        StaticFinding(
            tool="radon",
            rule=f"CC-{f['rank']}",
            severity="warning",
            message=f"{f['name']} has cyclomatic complexity {f['complexity']} (rank {f['rank']})",
            line=f["line"],
        )
        for f in functions
        if f["complexity"] > CC_HIGH
    ]
    complexities = [f["complexity"] for f in functions] or [0]
    metrics = {
        "cyclomatic": {
            "functions": functions,
            "max": max(complexities),
            "average": round(sum(complexities) / len(complexities), 2),
        },
        "maintainability_index": round(mi_visit(source, multi=True), 2),
        "raw": {"loc": raw.loc, "sloc": raw.sloc, "lloc": raw.lloc, "comments": raw.comments, "blank": raw.blank},
        "halstead": {
            "volume": round(halstead.volume, 2),
            "difficulty": round(halstead.difficulty, 2),
            "estimated_bugs": round(halstead.bugs, 4),
        },
    }
    return findings, metrics, {"status": "ok", "version": _version("radon")}


def analyze_source(source: str, tools: list[str] | None = None, timeout: float | None = None) -> StaticReport:
    settings = get_settings()
    tools = tools if tools is not None else settings.static_analysis_tools
    timeout = timeout or settings.static_analysis_timeout_s
    report = StaticReport()
    try:
        compile(source, "candidate.py", "exec", dont_inherit=True, flags=0x400)  # PyCF_ONLY_AST
    except SyntaxError as exc:
        report.findings.append(
            StaticFinding(
                tool="python",
                rule="syntax-error",
                severity="error",
                message=str(exc.msg),
                line=exc.lineno,
                column=exc.offset,
            )
        )
        report.tools = {t: {"status": "skipped", "detail": "syntax error"} for t in tools}
        return report

    with tempfile.TemporaryDirectory(prefix="aicb-static-") as tmp:
        workdir = Path(tmp)
        (workdir / "candidate.py").write_text(source, encoding="utf-8")
        # Stub so `from aicb_support import ListNode` type-checks.
        shutil.copy(HARNESS_DIR / "aicb_support.py", workdir / "aicb_support.py")
        runners = {"ruff": _ruff, "mypy": _mypy, "bandit": _bandit}
        for tool in tools:
            try:
                if tool == "radon":
                    found, metrics, info = _radon(source)
                    report.metrics.update(metrics)
                elif tool in runners:
                    found, info = runners[tool](workdir, timeout)
                else:
                    report.tools[tool] = {"status": "skipped", "detail": "unknown tool"}
                    continue
                report.findings.extend(found)
                report.tools[tool] = info
            except (subprocess.TimeoutExpired, OSError, ValueError) as exc:
                report.tools[tool] = {"status": "error", "detail": f"{type(exc).__name__}: {exc}"[:300]}
    report.findings.sort(key=lambda f: (f.line or 0, f.tool, f.rule))
    return report
