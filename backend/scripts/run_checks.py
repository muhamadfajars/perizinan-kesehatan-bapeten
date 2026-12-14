from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET


def discover(backend, patterns):
    available = sorted(
        [
            *backend.joinpath("tests").rglob("test_*.py"),
            *backend.joinpath("engine/tests").rglob("test_*.py"),
        ]
    )
    if not patterns:
        return available
    selected = [p for p in available if any(p.match(pattern) for pattern in patterns)]
    unmatched = [pattern for pattern in patterns if not any(p.match(pattern) for p in available)]
    if unmatched:
        raise ValueError("No test modules matched: " + ", ".join(unmatched))
    return selected


def test_environment(backend, data):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("BAPETEN_", "PYTEST_"))}
    env.update(
        PYTHONPATH=os.pathsep.join((str(backend), str(backend / "engine"))),
        PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
        BAPETEN_DATA_DIR=str(data),
        BAPETEN_API_TOKEN="test-only-token",
        BAPETEN_ALLOW_UNAUTHENTICATED_LOCAL_DEV="0",
        BAPETEN_VPN_MULTIUSER="0",
        BAPETEN_CORS_ORIGINS="http://localhost:5173,http://127.0.0.1:5173",
        BAPETEN_FRONTEND_DIST="",
        BAPETEN_DEV_MODE="0",
        BAPETEN_EXTRACTION_CACHE="0",
        BAPETEN_LLM_CACHE="0",
        BAPETEN_OCR_PAGE_CACHE="0",
        BAPETEN_ANALYSIS_WORKERS="1",
        BAPETEN_OCR_PROCESSES="2",
        BAPETEN_OCR_CPU_THREADS="1",
        BAPETEN_LABEL_PARALLEL="0",
        BAPETEN_PROTECTION_LLM="1",
        BAPETEN_VISION_OCR="1",
        BAPETEN_OLLAMA_URL="http://127.0.0.1:1",
        BAPETEN_LLM_TIMEOUT="1",
        BAPETEN_VISION_TIMEOUT="1",
        BAPETEN_LLM_QUEUE_WAIT="0",
        BAPETEN_VISION_QUEUE_WAIT="0",
        BAPETEN_LLM_MAX_CONCURRENT="1",
        BAPETEN_LLM_THREADS="1",
        BAPETEN_VISION_THREADS="1",
        BAPETEN_TESS_LANG="ind+eng",
        BAPETEN_CLASSIFY_CONCURRENCY="2",
        BAPETEN_MAX_FILE_MB="40",
        BAPETEN_MAX_DOCUMENTS="120",
    )
    return env


def preflight():
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import pytest; from fastapi.testclient import TestClient; import ruff",
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode:
        print(result.stdout + result.stderr, file=sys.stderr)
        print(
            f"Install test dependencies with this interpreter:\n"
            f"{sys.executable} -m pip install -r backend/requirements-dev.txt",
            file=sys.stderr,
        )
    return result.returncode == 0


def run_suite(backend, module, workspace, timeout):
    workspace.mkdir(parents=True, exist_ok=True)
    report = workspace / "junit.xml"
    command = [
        sys.executable,
        "-m",
        "pytest",
        str(module),
        "-v",
        "-ra",
        "--tb=short",
        "--override-ini=addopts=",
        "--confcutdir=" + str(backend),
        "--junitxml=" + str(report),
        "-p",
        "no:cacheprovider",
    ]
    started = time.monotonic()
    process = subprocess.Popen(
        command,
        cwd=backend,
        env=test_environment(backend, workspace / "data"),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=os.name == "posix",
    )
    timed_out = False
    try:
        output, _ = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGKILL)
        else:
            process.kill()
        output, _ = process.communicate()
    result = {
        "module": str(module.relative_to(backend)),
        "exit_code": process.returncode,
        "status": "timeout" if timed_out else "failed",
        "seconds": round(time.monotonic() - started, 3),
        "passed": 0,
        "failed": 0,
        "errors": 0,
        "skipped": 0,
        "cases": [],
    }
    report_valid = False
    if report.exists():
        try:
            for case in ET.parse(report).iter("testcase"):
                status = "passed"
                for tag, count in (
                    ("failure", "failed"),
                    ("error", "errors"),
                    ("skipped", "skipped"),
                ):
                    detail = case.find(tag)
                    if detail is not None:
                        status = count
                        break
                result[status] += 1
                result["cases"].append(
                    {
                        "name": case.get("classname", "") + "::" + case.get("name", ""),
                        "status": status,
                    }
                )
            report_valid = True
        except ET.ParseError:
            output += "\nCould not parse the test report.\n"
    if (
        not timed_out
        and process.returncode == 0
        and report_valid
        and result["passed"] > 0
        and result["failed"] == result["errors"] == 0
    ):
        result["status"] = "passed"
    if not result["cases"]:
        output += "\nNo test cases were reported; this module is not a PASS.\n"
    return result, output


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Run each backend test module in an isolated pytest process."
    )
    parser.add_argument(
        "--module",
        action="append",
        default=[],
        help="Module filename or glob; repeat to select several.",
    )
    parser.add_argument(
        "--timeout", type=float, default=180, help="Maximum seconds per module (default: 180)."
    )
    parser.add_argument(
        "--json-report", type=Path, help="Write per-module and per-test results as JSON."
    )
    args = parser.parse_args(argv)
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout must be finite and positive")
    backend = Path(__file__).resolve().parents[1]
    try:
        modules = discover(backend, args.module)
    except ValueError as exc:
        parser.error(str(exc))
    if not modules:
        parser.error("No test modules found")
    if not preflight():
        return 2
    results = []
    with tempfile.TemporaryDirectory(prefix="bapeten-checks-") as temporary:
        for index, module in enumerate(modules):
            print(f"RUN {module.relative_to(backend)}", flush=True)
            result, output = run_suite(backend, module, Path(temporary) / str(index), args.timeout)
            results.append(result)
            print(output, flush=True)
            print(
                f"{result['status'].upper()} {result['module']}: "
                f"{result['passed']} passed, {result['failed']} failed, "
                f"{result['errors']} errors, {result['skipped']} skipped",
                flush=True,
            )
    passed = sum(r["status"] == "passed" for r in results)
    summary = {
        "modules": len(results),
        "modules_passed": passed,
        **{key: sum(r[key] for r in results) for key in ("passed", "failed", "errors", "skipped")},
    }
    print(json.dumps(summary, indent=2), flush=True)
    if args.json_report:
        args.json_report.parent.mkdir(parents=True, exist_ok=True)
        args.json_report.write_text(
            json.dumps({"summary": summary, "results": results}, indent=2) + "\n", encoding="utf-8"
        )
    return int(passed != len(results))


if __name__ == "__main__":
    raise SystemExit(main())
