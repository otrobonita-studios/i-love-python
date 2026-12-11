"""Unit tests for panel/telemetry.py: honest statuses and real parsing logic.

The subprocess layer (_run) is monkeypatched with canned outputs, so every
parse branch is exercised deterministically while the honesty rules are
asserted: failures stay failures, timeouts are warnings, missing tools are
"unavailable" - never fake passes.
"""

from __future__ import annotations

import json
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest

import panel.telemetry as tel


def _fake_run(
    table: dict[str, tuple[int, str]],
) -> Callable[[list[str], int], tuple[int, str, float]]:
    def fake_run(cmd: list[str], timeout: int) -> tuple[int, str, float]:
        joined = " ".join(cmd)
        for key, value in table.items():
            if key in joined:
                return value[0], value[1], 0.01
        raise AssertionError(f"unexpected command in telemetry test: {joined}")

    return fake_run


CLEAN_TABLE: dict[str, tuple[int, str]] = {
    "ruff format": (0, "47 files already formatted\n"),
    "ruff check": (0, "All checks passed!\n"),
    "mypy": (0, "Success: no issues found in 28 source files\n"),
    "pytest": (0, "69 passed in 3.21s\n"),
    "radon": (0, "    F 53:0 to_svg - A\n    F 10:0 heart_point - A\n    C 1:0 LoadSpec - B\n"),
    "bandit": (0, "no issues identified\n"),
    "pip_audit": (0, "No known vulnerabilities found\n"),
    "scripts/lang_audit.py": (0, "ok\n"),
}


@pytest.fixture(autouse=True)
def _fresh_collect_state() -> None:
    """collect() remembers its last run (cooldown); never leak it between tests."""
    tel.reset_collect_state()


@pytest.fixture
def clean_tools(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(tel, "_run", _fake_run(CLEAN_TABLE))
    monkeypatch.setattr(tel, "GENERATED_DIR", tmp_path / "telemetry")


def _patch_failing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    key: str,
    value: tuple[int, str],
) -> None:
    table = dict(CLEAN_TABLE)
    table[key] = value
    monkeypatch.setattr(tel, "_run", _fake_run(table))
    monkeypatch.setattr(tel, "GENERATED_DIR", tmp_path / "telemetry")


def test_collect_reports_all_tools_in_order(clean_tools: None) -> None:
    report = tel.collect()
    assert [t.name for t in report.tools] == list(tel.TOOL_ORDER)
    assert all(t.status == "pass" for t in report.tools)
    assert report.python


def test_display_command_is_portable(clean_tools: None) -> None:
    report = tel.collect()
    assert report.python
    assert "\\" not in report.python  # version, not a box-specific path
    for tool in report.tools:
        assert tool.command.startswith("python ")
        assert tel.PY not in tool.command
    # Module runners use -m; lang-audit invokes a script path directly.
    by_name = {t.name: t for t in report.tools}
    assert "-m" in by_name["ruff format"].command
    assert "-m" not in by_name["lang-audit"].command
    assert "scripts/lang_audit.py" in by_name["lang-audit"].command


def test_cached_report_never_collects(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(tel, "GENERATED_DIR", tmp_path / "telemetry")
    calls = {"n": 0}

    def boom() -> tel.TelemetryReport:
        calls["n"] += 1
        raise AssertionError("collect must not run on cache-only reads")

    monkeypatch.setattr(tel, "collect", boom)
    assert tel.cached_report() is None
    assert calls["n"] == 0

    report = tel.TelemetryReport(
        tools=(),
        coverage_pct=None,
        coverage_files=(),
        complexity=None,
        python="3.12.0",
        generated_at="2026-01-01T00:00:00+00:00",
    )
    path = tel.write_report(report, tmp_path / "telemetry" / "report.json")
    monkeypatch.setattr(tel, "GENERATED_DIR", path.parent)
    loaded = tel.cached_report()
    assert loaded is not None
    assert loaded.python == "3.12.0"
    assert calls["n"] == 0


def test_collect_is_single_flight(monkeypatch: pytest.MonkeyPatch) -> None:
    active = 0
    max_active = 0
    lock = threading.Lock()

    def slow_unlocked() -> tel.TelemetryReport:
        nonlocal active, max_active
        with lock:
            active += 1
            max_active = max(max_active, active)
        time.sleep(0.08)
        with lock:
            active -= 1
        return tel.TelemetryReport(
            tools=(),
            coverage_pct=None,
            coverage_files=(),
            complexity=None,
            python="3.12.0",
            generated_at="2026-01-01T00:00:00+00:00",
        )

    results: list[tel.TelemetryReport] = []
    calls = {"n": 0}

    def counted() -> tel.TelemetryReport:
        calls["n"] += 1
        return slow_unlocked()

    monkeypatch.setattr(tel, "_collect_unlocked", counted)

    def worker() -> None:
        # cooldown 0: only the in-flight reuse may explain a shared run
        results.append(tel.collect(cooldown_s=0))

    threads = [threading.Thread(target=worker) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)
        assert not thread.is_alive()
    assert len(results) == 3
    assert max_active == 1
    # waiters reuse the in-flight run instead of queueing a second full run
    assert calls["n"] < 3


def test_collect_cooldown_reuses_last_run(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"n": 0}

    def fake_unlocked() -> tel.TelemetryReport:
        calls["n"] += 1
        return tel.TelemetryReport(
            tools=(),
            coverage_pct=None,
            coverage_files=(),
            complexity=None,
            python="3.12.0",
            generated_at=f"run-{calls['n']}",
        )

    monkeypatch.setattr(tel, "_collect_unlocked", fake_unlocked)
    first = tel.collect(cooldown_s=60)
    second = tel.collect(cooldown_s=60)
    assert second is first
    assert calls["n"] == 1
    third = tel.collect(cooldown_s=0)
    assert third.generated_at == "run-2"
    assert calls["n"] == 2


def test_display_command_hides_checkout_root() -> None:
    cmd = [tel.PY, "-m", "pytest", f"--cov-report=json:{tel.ROOT / 'generated' / 'c.json'}"]
    shown = tel._display_command(cmd)
    assert str(tel.ROOT) not in shown
    assert shown == "python -m pytest --cov-report=json:generated/c.json"


def test_collect_parses_complexity(clean_tools: None) -> None:
    report = tel.collect()
    assert report.complexity == tel.Complexity(a=2, b=1, c=0, d=0, e=0)
    assert tel.complexity_detail(report.complexity) == "A:2 B:1 C:0 D:0 E:0"


def test_coverage_json_parsed_into_files(clean_tools: None, tmp_path: Path) -> None:
    gen = tmp_path / "telemetry"
    gen.mkdir(parents=True, exist_ok=True)
    payload = {
        "files": {
            "art\\heart.py": {"summary": {"covered_lines": 40, "num_statements": 40}},
            "art\\__init__.py": {"summary": {"covered_lines": 0, "num_statements": 0}},
            "panel\\telemetry.py": {"summary": {"covered_lines": 50, "num_statements": 100}},
        },
        "totals": {"covered_lines": 90, "num_statements": 140},
    }
    (gen / "coverage.json").write_text(json.dumps(payload), encoding="utf-8")
    pct, files = tel._parse_coverage_json()
    assert pct == pytest.approx(100 * 90 / 140)
    assert [f.path for f in files] == ["art/heart.py", "panel/telemetry.py"]
    assert files[1].pct == pytest.approx(50.0)


def test_parse_coverage_json_without_file(clean_tools: None) -> None:
    pct, files = tel._parse_coverage_json()
    assert pct is None
    assert files == ()


def test_failed_tool_stays_failed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _patch_failing(
        monkeypatch,
        tmp_path,
        "ruff check",
        (1, "F401 `os` imported but unused\nFound 1 error.\n"),
    )
    report = tel.collect()
    by_name = {t.name: t for t in report.tools}
    assert by_name["ruff lint"].status == "fail"
    assert "F401" in by_name["ruff lint"].detail
    assert by_name["mypy --strict"].status == "pass"


def test_missing_executable_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(cmd: list[str], timeout: int) -> tuple[int, str, float]:
        raise FileNotFoundError("nope")

    monkeypatch.setattr(tel, "_run", boom)
    result = tel.run_ruff_format()
    assert result.status == "unavailable"
    assert "not found" in result.detail


def test_tool_module_not_installed_is_unavailable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _patch_failing(
        monkeypatch, tmp_path, "mypy", (1, "/usr/local/bin/python: No module named mypy\n")
    )
    result = tel.run_mypy()
    assert result.status == "unavailable"
    assert "mypy is not installed" in result.detail


def test_radon_not_installed_is_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    table = dict(CLEAN_TABLE)
    table["radon"] = (1, "C:\\Py\\python.exe: No module named radon\n")
    monkeypatch.setattr(tel, "_run", _fake_run(table))
    assert tel.run_radon().status == "unavailable"


def test_import_error_inside_tests_stays_a_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out = "E   ModuleNotFoundError: No module named 'nicegui'\n1 failed in 0.2s\n"
    _patch_failing(monkeypatch, tmp_path, "pytest", (1, out))
    assert tel.missing_module(1, out) is None
    assert tel.run_pytest().status == "fail"


def test_timeout_is_warn_not_crash(monkeypatch: pytest.MonkeyPatch) -> None:
    def slow(cmd: list[str], timeout: int) -> tuple[int, str, float]:
        raise subprocess.TimeoutExpired(cmd, timeout)

    monkeypatch.setattr(tel, "_run", slow)
    result = tel.run_bandit()
    assert result.status == "warn"
    assert "timed out" in result.detail


def test_pip_audit_offline_is_warn(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _patch_failing(monkeypatch, tmp_path, "pip_audit", (2, "error: unable to perform audit\n"))
    result = tel.run_pip_audit()
    assert result.status == "warn"
    assert "offline" in result.detail


def test_pip_audit_vulnerabilities_fail(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _patch_failing(
        monkeypatch,
        tmp_path,
        "pip_audit",
        (1, "Name: requests  Vulnerabilities: 1  ID: PYSEC-2024-001\n"),
    )
    result = tel.run_pip_audit()
    assert result.status == "fail"
    assert "PYSEC-2024-001" in result.detail


def test_radon_warns_on_complex_functions(monkeypatch: pytest.MonkeyPatch) -> None:
    table = dict(CLEAN_TABLE)
    table["radon"] = (0, "    F 10:0 parse_ndjson - D\n    F 20:0 loop - E\n")
    monkeypatch.setattr(tel, "_run", _fake_run(table))
    result = tel.run_radon()
    assert result.status == "warn"
    assert "D:1" in result.detail
    assert "E:1" in result.detail


def test_report_roundtrip(clean_tools: None, tmp_path: Path) -> None:
    report = tel.collect()
    path = tel.write_report(report, tmp_path / "report.json")
    loaded = tel.load_report(path)
    assert loaded is not None
    assert [t.name for t in loaded.tools] == [t.name for t in report.tools]
    assert loaded.coverage_pct == report.coverage_pct
    assert loaded.complexity == report.complexity


def test_load_report_missing_returns_none(tmp_path: Path) -> None:
    assert tel.load_report(tmp_path / "nope.json") is None


def test_load_report_corrupt_returns_none(tmp_path: Path) -> None:
    bad = tmp_path / "report.json"
    bad.write_text("{not json", encoding="utf-8")
    assert tel.load_report(bad) is None


def test_main_returns_zero_when_clean(
    clean_tools: None, capsys: pytest.CaptureFixture[str]
) -> None:
    assert tel.main() == 0
    out = capsys.readouterr().out
    assert "ruff format" in out
    assert "pass" in out


def test_main_returns_one_when_failing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _patch_failing(monkeypatch, tmp_path, "bandit", (1, ">> Issue: [B101:assert_used]\n"))
    assert tel.main() == 1
    out = capsys.readouterr().out
    assert "fail" in out
