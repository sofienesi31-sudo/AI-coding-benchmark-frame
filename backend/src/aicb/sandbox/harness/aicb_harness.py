#!/usr/bin/env python3
"""aicb sandbox harness.

Runs INSIDE the sandbox container. Standard library only, so it can be audited on
its own. Reads one job (JSON) on stdin and writes one result (JSON) on stdout.

The harness is not a security boundary: candidate code runs in this same process
tree and could tamper with it. Isolation comes from the container (no network,
non-root, read-only root filesystem, cgroup limits). The harness only provides
per-test isolation (fork per test), per-test limits and measurement.

Expected outputs are never sent to the harness. It returns raw outputs, and the host
compares them.
"""

from __future__ import annotations

import base64
import copy
import gc
import io
import itertools
import json
import linecache
import math
import os
import sys
import tempfile
import time
import traceback
import tracemalloc
import types

PROTOCOL = 1
CANDIDATE_FILE = "candidate.py"
DRIVER_FILE = "<driver>"
MAX_TRACEBACK_CHARS = 4000
MAX_CAPTURED_STDOUT = 2000
MAX_RESULT_CHARS = 32_000_000
MAX_MATERIALIZED_ITEMS = 1_000_000
HARNESS_DIR = os.path.dirname(os.path.abspath(__file__))
CAN_FORK = hasattr(os, "fork")
MARKERS = frozenset({"__tuple__", "__set__", "__dict__", "__bytes__", "__float__", "__repr__"})

if HARNESS_DIR not in sys.path:
    sys.path.insert(0, HARNESS_DIR)

import aicb_support  # noqa: E402

# ------------------------------------------------------------------------------------
# Encoding (independent copy of aicb.serialization; kept in sync by tests)
# ------------------------------------------------------------------------------------


class EncodingError(ValueError):
    pass


def _sort_key(encoded):
    return json.dumps(encoded, sort_keys=True, ensure_ascii=False)


def encode(value, _depth=0):
    if _depth > 200:
        raise EncodingError("value nested too deeply to encode")
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if math.isnan(value):
            return {"__float__": "nan"}
        if math.isinf(value):
            return {"__float__": "inf" if value > 0 else "-inf"}
        return value
    if isinstance(value, list):
        return [encode(v, _depth + 1) for v in value]
    if isinstance(value, tuple):
        return {"__tuple__": [encode(v, _depth + 1) for v in value]}
    if isinstance(value, (set, frozenset)):
        return {"__set__": sorted((encode(v, _depth + 1) for v in value), key=_sort_key)}
    if isinstance(value, dict):
        if all(isinstance(k, str) for k in value) and not (MARKERS & value.keys()):
            return {k: encode(v, _depth + 1) for k, v in value.items()}
        return {"__dict__": [[encode(k, _depth + 1), encode(v, _depth + 1)] for k, v in value.items()]}
    if isinstance(value, (bytes, bytearray)):
        return {"__bytes__": base64.b64encode(bytes(value)).decode("ascii")}
    return {"__repr__": repr(value)[:1000], "__type__": type(value).__name__}


def _hashable(value):
    if isinstance(value, list):
        return tuple(_hashable(v) for v in value)
    if isinstance(value, set):
        return frozenset(value)
    if isinstance(value, dict):
        return tuple(sorted(((k, _hashable(v)) for k, v in value.items()), key=repr))
    return value


def decode(data, _depth=0):
    if _depth > 200:
        raise EncodingError("value nested too deeply to decode")
    if data is None or isinstance(data, (bool, int, float, str)):
        return data
    if isinstance(data, list):
        return [decode(v, _depth + 1) for v in data]
    if isinstance(data, dict):
        if "__tuple__" in data:
            return tuple(decode(v, _depth + 1) for v in data["__tuple__"])
        if "__set__" in data:
            return {_hashable(decode(v, _depth + 1)) for v in data["__set__"]}
        if "__dict__" in data:
            return {_hashable(decode(k, _depth + 1)): decode(v, _depth + 1) for k, v in data["__dict__"]}
        if "__bytes__" in data:
            return base64.b64decode(data["__bytes__"])
        if "__float__" in data:
            return float(data["__float__"])
        return {k: decode(v, _depth + 1) for k, v in data.items()}
    raise EncodingError("cannot decode value")


# ------------------------------------------------------------------------------------
# Coverage via sys.monitoring (Python 3.12+), low overhead: each line reports once.
# ------------------------------------------------------------------------------------

_COVERED = set()
_MONITORING = hasattr(sys, "monitoring")
_TOOL_ID = None


def _line_callback(code, line):
    if code.co_filename == CANDIDATE_FILE:
        _COVERED.add(line)
    return sys.monitoring.DISABLE


def coverage_start():
    global _TOOL_ID
    if not _MONITORING:
        return
    mon = sys.monitoring
    if _TOOL_ID is None:
        for tool_id in (mon.COVERAGE_ID, 3, 4):
            try:
                mon.use_tool_id(tool_id, "aicb-coverage")
                _TOOL_ID = tool_id
                break
            except ValueError:
                continue
        if _TOOL_ID is None:
            return
    mon.register_callback(_TOOL_ID, mon.events.LINE, _line_callback)
    mon.set_events(_TOOL_ID, mon.events.LINE)


def coverage_stop():
    if _MONITORING and _TOOL_ID is not None:
        sys.monitoring.set_events(_TOOL_ID, 0)


def executable_lines(code_obj):
    lines = set()
    stack = [code_obj]
    while stack:
        co = stack.pop()
        for _, _, line in co.co_lines():
            if line:
                lines.add(line)
        stack.extend(c for c in co.co_consts if isinstance(c, types.CodeType))
    return lines


# ------------------------------------------------------------------------------------
# Loading candidate and driver
# ------------------------------------------------------------------------------------


def describe_exception(exc):
    tb = traceback.TracebackException.from_exception(exc, limit=-12)
    frames = [f for f in tb.stack if f.filename in (CANDIDATE_FILE, DRIVER_FILE)]
    location = None
    for frame in reversed(frames):
        if frame.filename == CANDIDATE_FILE:
            location = {"file": frame.filename, "line": frame.lineno, "function": frame.name}
            break
    lines = ["Traceback (candidate frames only):\n"]
    for frame in frames:
        lines.append('  File "%s", line %s, in %s\n' % (frame.filename, frame.lineno, frame.name))
        if frame.line:
            lines.append("    %s\n" % frame.line.strip())
    lines.extend(tb.format_exception_only())
    text = "".join(lines)
    return {
        "type": type(exc).__name__,
        "mro": [cls.__name__ for cls in type(exc).__mro__],
        "message": str(exc)[:1000],
        "location": location,
        "traceback": text[-MAX_TRACEBACK_CHARS:],
    }


def load_candidate(source, collect_coverage):
    module = types.ModuleType("candidate")
    module.__file__ = CANDIDATE_FILE
    try:
        code_obj = compile(source, CANDIDATE_FILE, "exec", dont_inherit=True)
    except SyntaxError as exc:
        return None, {
            "phase": "compile",
            "type": "SyntaxError",
            "mro": ["SyntaxError", "Exception", "BaseException", "object"],
            "message": str(exc.msg),
            "location": {"file": CANDIDATE_FILE, "line": exc.lineno, "function": None},
            "traceback": "",
        }, set()
    sys.modules["candidate"] = module
    linecache.cache[CANDIDATE_FILE] = (len(source), None, source.splitlines(True), CANDIDATE_FILE)
    if collect_coverage:
        coverage_start()
    try:
        exec(code_obj, module.__dict__)  # isolation is provided by the container, not by exec
    except BaseException as exc:  # noqa: BLE001 - report every failure at import time
        info = describe_exception(exc)
        info["phase"] = "import"
        return None, info, set()
    finally:
        coverage_stop()
    return module, None, executable_lines(code_obj)


def load_driver(source):
    namespace = {"__name__": "aicb_driver", "aicb_support": aicb_support}
    exec(compile(source, DRIVER_FILE, "exec", dont_inherit=True), namespace)
    return namespace["drive"]


# ------------------------------------------------------------------------------------
# Adapters
# ------------------------------------------------------------------------------------


def _write_text_file(content):
    fd, path = tempfile.mkstemp(prefix="input-", suffix=".txt")
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
        handle.write(content)
    return path


ARG_ADAPTERS = {
    "linked_list": aicb_support.list_to_linked,
    "tree": aicb_support.list_to_tree,
    "iter": iter,
    "tuple": tuple,
    "set": set,
    "tuples": lambda items: [tuple(i) for i in items],
    "text_file": _write_text_file,
}


def _materialize(result):
    items = list(itertools.islice(result, MAX_MATERIALIZED_ITEMS + 1))
    if len(items) > MAX_MATERIALIZED_ITEMS:
        raise OverflowError("iterator produced more than %d items" % MAX_MATERIALIZED_ITEMS)
    return items


RESULT_ADAPTERS = {
    "linked_list": aicb_support.linked_to_list,
    "tree": aicb_support.tree_to_list,
    "list": _materialize,
    "sorted": sorted,
    "repr": repr,
}


def adapt_args(args, adapters):
    out = list(args)
    for index, name in enumerate(adapters or []):
        if name is not None and index < len(out):
            out[index] = ARG_ADAPTERS[name](out[index])
    return out


def run_class_ops(cls, ctor_args, operations):
    instance = cls(*ctor_args)
    results = []
    for operation in operations:
        name, op_args = operation[0], operation[1] if len(operation) > 1 else []
        try:
            results.append(getattr(instance, name)(*op_args))
        except Exception as exc:  # noqa: BLE001 - recorded as data
            results.append({"__error__": type(exc).__name__})
    return results


def make_call(module, invocation, driver):
    kind = invocation.get("kind", "function")
    entry = invocation["entry_point"]
    result_adapter = RESULT_ADAPTERS.get(invocation.get("result_adapter") or "")

    def call(args, kwargs):
        if kind == "custom":
            result = driver(module, *args, **kwargs)
        elif kind == "class_ops":
            result = run_class_ops(getattr(module, entry), args[0], args[1])
        else:
            result = getattr(module, entry)(*args, **kwargs)
        return result_adapter(result) if result_adapter else result

    return call


# ------------------------------------------------------------------------------------
# Test and workload execution
# ------------------------------------------------------------------------------------


def _encode_result(value):
    encoded = encode(value)
    size = len(json.dumps(encoded))
    if size > MAX_RESULT_CHARS:
        raise OverflowError("result too large to return (%d chars)" % size)
    return encoded


def execute_test(call, invocation, test, collect_coverage):
    args = decode(test.get("args", []))
    kwargs = decode(test.get("kwargs", {}))
    captured = io.StringIO()
    outcome = {"status": "ok"}
    real_stdout = sys.stdout
    try:
        args = adapt_args(args, invocation.get("arg_adapters"))
    except Exception as exc:  # noqa: BLE001
        return {"status": "harness_error", "error": describe_exception(exc)}
    if collect_coverage:
        coverage_start()
    sys.stdout = captured
    tracemalloc.start()
    start = time.perf_counter()
    failure = None
    try:
        value = call(args, kwargs)
        outcome["duration_ms"] = (time.perf_counter() - start) * 1000.0
        outcome["peak_memory_bytes"] = tracemalloc.get_traced_memory()[1]
    except BaseException as exc:  # noqa: BLE001 - SystemExit etc. are test failures too
        outcome["duration_ms"] = (time.perf_counter() - start) * 1000.0
        outcome["peak_memory_bytes"] = tracemalloc.get_traced_memory()[1]
        failure = exc
    finally:
        sys.stdout = real_stdout
        coverage_stop()
        tracemalloc.stop()
    if failure is not None:
        outcome["status"] = "memory_error" if isinstance(failure, MemoryError) else "error"
        outcome["error"] = describe_exception(failure)
    else:
        try:
            outcome["value"] = _encode_result(value)
        except Exception as exc:  # noqa: BLE001
            outcome["status"] = "error"
            outcome["error"] = describe_exception(exc)
            outcome["error"]["phase"] = "encode_result"
    outcome["stdout"] = captured.getvalue()[:MAX_CAPTURED_STDOUT]
    if collect_coverage:
        outcome["lines"] = sorted(_COVERED)
    return outcome


def run_workload(call, invocation, workload):
    base_args = decode(workload.get("args", []))
    base_kwargs = decode(workload.get("kwargs", {}))
    adapters = invocation.get("arg_adapters")
    sink = io.StringIO()
    real_stdout = sys.stdout

    def fresh():
        return adapt_args(copy.deepcopy(base_args), adapters), copy.deepcopy(base_kwargs)

    sys.stdout = sink
    try:
        # Warm-up call: its output is returned for verification and is not timed.
        args, kwargs = fresh()
        first = call(args, kwargs)
        timings = []
        for _ in range(int(workload.get("repeats", 5))):
            args, kwargs = fresh()
            gc.collect()
            start = time.perf_counter_ns()
            call(args, kwargs)
            timings.append((time.perf_counter_ns() - start) / 1e6)
        # Separate run for memory so tracemalloc overhead does not distort timings.
        args, kwargs = fresh()
        gc.collect()
        tracemalloc.start()
        tracemalloc.reset_peak()
        call(args, kwargs)
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
    except MemoryError as exc:
        return {"status": "memory_error", "error": describe_exception(exc)}
    except BaseException as exc:  # noqa: BLE001
        return {"status": "error", "error": describe_exception(exc)}
    finally:
        sys.stdout = real_stdout
    try:
        output = _encode_result(first)
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "error": describe_exception(exc)}
    return {"status": "ok", "timings_ms": timings, "peak_memory_bytes": peak, "value": output}


# ------------------------------------------------------------------------------------
# Per-test process isolation
# ------------------------------------------------------------------------------------


def _current_vm_bytes():
    try:
        with open("/proc/self/statm") as handle:
            pages = int(handle.read().split()[0])
        return pages * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, IndexError):
        return 0


def _apply_child_limits(memory_mb, timeout_s):
    import resource

    if memory_mb:
        limit = _current_vm_bytes() + int(memory_mb) * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    cpu = int(math.ceil(timeout_s)) + 1
    resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu + 1))


def _write_all(fd, data):
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        view = view[written:]


def run_isolated(fn, timeout_s, memory_mb):
    if not CAN_FORK:
        # Development fallback (Windows): no per-test isolation or timeout.
        try:
            return fn()
        except BaseException as exc:  # noqa: BLE001
            return {"status": "harness_error", "error": describe_exception(exc)}

    import select
    import signal

    read_fd, write_fd = os.pipe()
    pid = os.fork()
    if pid == 0:  # child
        status = 0
        try:
            os.close(read_fd)
            os.setpgid(0, 0)
            _apply_child_limits(memory_mb, timeout_s)
            payload = json.dumps(fn()).encode("utf-8")
        except BaseException as exc:  # noqa: BLE001
            try:
                payload = json.dumps(
                    {"status": "harness_error", "error": {"type": type(exc).__name__, "message": str(exc)[:500]}}
                ).encode("utf-8")
            except BaseException:  # noqa: BLE001
                payload = b'{"status": "harness_error"}'
        try:
            _write_all(write_fd, payload)
        except BaseException:  # noqa: BLE001
            status = 3
        os._exit(status)

    os.close(write_fd)
    chunks = []
    deadline = time.monotonic() + timeout_s
    timed_out = False
    started = time.perf_counter()
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            timed_out = True
            break
        ready, _, _ = select.select([read_fd], [], [], remaining)
        if not ready:
            timed_out = True
            break
        chunk = os.read(read_fd, 1 << 20)
        if not chunk:
            break
        chunks.append(chunk)
    if timed_out:
        for target in (-pid, pid):
            try:
                os.kill(target, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
    _, wait_status = os.waitpid(pid, 0)
    os.close(read_fd)
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    if timed_out:
        return {"status": "timeout", "wall_ms": elapsed_ms, "limit_s": timeout_s}
    if os.WIFSIGNALED(wait_status):
        sig = os.WTERMSIG(wait_status)
        if sig == signal.SIGXCPU:
            return {"status": "timeout", "wall_ms": elapsed_ms, "limit_s": timeout_s, "reason": "cpu_limit"}
        if not chunks:
            name = signal.Signals(sig).name if sig in signal.Signals._value2member_map_ else str(sig)
            return {"status": "crashed", "signal": name, "wall_ms": elapsed_ms}
    if not chunks:
        code = os.WEXITSTATUS(wait_status) if os.WIFEXITED(wait_status) else None
        return {"status": "crashed", "exit_code": code, "wall_ms": elapsed_ms,
                "reason": "process exited without reporting a result"}
    try:
        result = json.loads(b"".join(chunks).decode("utf-8"))
    except ValueError:
        return {"status": "crashed", "reason": "unparseable result from test process"}
    result["wall_ms"] = elapsed_ms
    return result


# ------------------------------------------------------------------------------------
# Entry point
# ------------------------------------------------------------------------------------


def main():
    job = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    if job.get("protocol") != PROTOCOL:
        raise SystemExit("unsupported protocol version")

    # Keep the protocol channel separate: candidate writes to fd 1 go to /dev/null.
    protocol_out = os.fdopen(os.dup(1), "w", encoding="utf-8")
    devnull = os.open(os.devnull, os.O_WRONLY)
    os.dup2(devnull, 1)
    sys.stdout = io.StringIO()

    workdir = tempfile.mkdtemp(prefix="aicb-")
    os.chdir(workdir)
    tempfile.tempdir = workdir

    collect_coverage = bool(job.get("collect_coverage", True)) and _MONITORING
    memory_mb = (job.get("limits") or {}).get("memory_mb")
    invocation = job["invocation"]
    response = {
        "protocol": PROTOCOL,
        "python_version": sys.version.split()[0],
        "per_test_isolation": CAN_FORK,
        "coverage_supported": _MONITORING,
        "import_error": None,
        "tests": [],
        "perf": [],
        "coverage": None,
    }

    module, import_error, executable = load_candidate(job["candidate_code"], collect_coverage)
    import_lines = set(_COVERED)
    if import_error is not None:
        response["import_error"] = import_error
        protocol_out.write(json.dumps(response))
        protocol_out.flush()
        return 0

    driver = None
    if invocation.get("kind") == "custom":
        driver = load_driver(invocation["driver_code"])
    call = make_call(module, invocation, driver)

    covered = set(import_lines)
    for test in job.get("tests", []):
        result = run_isolated(
            lambda t=test: execute_test(call, invocation, t, collect_coverage),
            float(test.get("timeout_s", 2.0)),
            memory_mb,
        )
        covered.update(result.pop("lines", []) or [])
        result["id"] = test["id"]
        response["tests"].append(result)

    stop_reason = None
    for workload in job.get("perf", []):
        if stop_reason is not None:
            # Workloads are ordered by size: a larger input after a timeout or memory
            # failure would only burn the same budget again.
            response["perf"].append({"id": workload["id"], "status": "skipped", "reason": stop_reason})
            continue
        result = run_isolated(
            lambda w=workload: run_workload(call, invocation, w),
            float(workload.get("timeout_s", 20.0)),
            memory_mb,
        )
        result["id"] = workload["id"]
        response["perf"].append(result)
        if result.get("status") in ("timeout", "memory_error", "crashed"):
            stop_reason = "skipped after %s on workload %s" % (result["status"], workload["id"])

    if collect_coverage:
        response["coverage"] = {
            "executable_lines": sorted(executable),
            "executed_lines": sorted(covered & executable),
        }
    protocol_out.write(json.dumps(response))
    protocol_out.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
