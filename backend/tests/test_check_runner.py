import json
import subprocess
import sys

import pytest

from scripts import run_checks as checks


def make_backend(tmp_path, source):
    backend = tmp_path / "backend"
    tests = backend / "tests"
    tests.mkdir(parents=True)
    module = tests / "test_synthetic.py"
    module.write_text(source, encoding="utf-8")
    return backend, module


def test_runner_collects_function_fixtures_and_unittest_and_reports_skips(tmp_path):
    backend, module = make_backend(
        tmp_path,
        """
import unittest
import pytest

def test_function(monkeypatch):
    monkeypatch.setenv("SYNTHETIC_SETTING", "ready")
    import os
    assert os.environ["SYNTHETIC_SETTING"] == "ready"

class SyntheticCase(unittest.TestCase):
    def test_class(self):
        self.assertEqual(2 + 2, 4)

@pytest.mark.skip(reason="optional document unavailable")
def test_optional():
    raise AssertionError("must not execute")
""",
    )
    result, output = checks.run_suite(backend, module, tmp_path / "run", 30)
    assert result["status"] == "passed", output
    assert (result["passed"], result["failed"], result["skipped"]) == (2, 0, 1)
    assert "optional document unavailable" in output


@pytest.mark.parametrize(
    "source",
    [
        "def test_failure():\n    assert False, 'synthetic failure'\n",
        "raise RuntimeError('synthetic import failure')\n",
        "value = 1\n",
        "import pytest\n@pytest.mark.skip(reason='unavailable')\ndef test_only_skip(): pass\n",
    ],
)
def test_runner_never_reports_failure_empty_or_all_skipped_as_pass(tmp_path, source):
    backend, module = make_backend(tmp_path, source)
    result, output = checks.run_suite(backend, module, tmp_path / "run", 30)
    assert result["status"] == "failed", output
    assert result["passed"] == 0


def test_runner_times_out_and_returns_control(tmp_path):
    backend, module = make_backend(
        tmp_path, "def test_wait():\n    import time\n    time.sleep(60)\n"
    )
    result, _ = checks.run_suite(backend, module, tmp_path / "run", 2)
    assert result["status"] == "timeout"
    assert result["exit_code"] != 0
    assert result["seconds"] < 15


def test_runner_isolates_data_and_settings_between_modules(tmp_path, monkeypatch):
    monkeypatch.setenv("BAPETEN_DATA_DIR", str(tmp_path / "private-production-data"))
    monkeypatch.setenv("BAPETEN_API_TOKEN", "private-token")
    monkeypatch.setenv("PYTEST_ADDOPTS", "--exitfirst")
    backend, module = make_backend(
        tmp_path,
        """
from pathlib import Path
import os

def test_isolation():
    root = Path(os.environ["BAPETEN_DATA_DIR"])
    assert not root.exists()
    root.mkdir(parents=True)
    (root / "sentinel").write_text("synthetic")
    assert os.environ["BAPETEN_API_TOKEN"] == "test-only-token"
    assert "PYTEST_ADDOPTS" not in os.environ
""",
    )
    for run in ("first", "second"):
        result, output = checks.run_suite(backend, module, tmp_path / run, 30)
        assert result["status"] == "passed", output
    assert not (tmp_path / "private-production-data").exists()


def test_discovery_finds_new_modules_and_rejects_misspelled_selection(tmp_path):
    backend, module = make_backend(tmp_path, "")
    engine_tests = backend / "engine" / "tests"
    engine_tests.mkdir(parents=True)
    nested = engine_tests / "future"
    nested.mkdir()
    future = nested / "test_future_module.py"
    future.touch()
    assert set(checks.discover(backend, [])) == {module, future}
    assert checks.discover(backend, [future.name]) == [future]
    with pytest.raises(ValueError, match="No test modules matched"):
        checks.discover(backend, ["test_typo.py"])


def test_main_writes_failure_report_and_keeps_nonzero_exit(tmp_path, monkeypatch):
    backend, module = make_backend(tmp_path, "def test_failure():\n    assert False\n")
    script = backend / "scripts" / "run_checks.py"
    monkeypatch.setattr(checks, "__file__", str(script))
    monkeypatch.setattr(checks, "preflight", lambda: True)
    report = tmp_path / "report" / "checks.json"
    assert checks.main(["--json-report", str(report)]) == 1
    content = json.loads(report.read_text())
    assert content["summary"]["failed"] == 1
    assert content["results"][0]["module"] == str(module.relative_to(backend))


def test_missing_dependencies_stop_before_collection_with_install_instructions(tmp_path):
    environment = tmp_path / "empty-environment"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(environment)], check=True)
    executable = environment / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    result = subprocess.run(
        [str(executable), checks.__file__, "--module", "test_check_runner.py"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 2
    assert "requirements-dev.txt" in result.stderr
    assert str(executable) in result.stderr
    assert "RUN " not in result.stdout
