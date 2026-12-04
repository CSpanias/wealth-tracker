from datetime import date
from io import StringIO
from pathlib import Path

import pytest
from rich.console import Console

from wealth_tracker import cli
from wealth_tracker.budget import BudgetItem, HouseholdBudget, save_budget
from wealth_tracker.model import Account
from wealth_tracker.storage import save_snapshot


@pytest.fixture
def output(monkeypatch):
    buffer = StringIO()
    console = Console(file=buffer, width=100, color_system=None)
    monkeypatch.setattr(cli, "console", console)
    monkeypatch.setattr(cli, "error_console", console)
    return buffer


@pytest.mark.parametrize("alias", [[], ["ui"]])
def test_launcher_defaults_to_packaged_dashboard_and_forwards_settings(
    tmp_path, monkeypatch, output, alias
):
    calls = []

    def launch(arguments, **kwargs):
        calls.append((arguments, kwargs))
        return 0

    monkeypatch.setattr(cli.subprocess, "call", launch)
    db = tmp_path / "custom.db"
    assert cli.main(["--db", str(db), *alias, "--port", "8512"]) == 0
    arguments, options = calls[0]
    entrypoint = Path(arguments[4])
    assert entrypoint == Path(cli.__file__).with_name("ui.py")
    assert entrypoint.is_file()
    assert "--server.address=127.0.0.1" in arguments
    assert "--server.port=8512" in arguments
    assert "--browser.gatherUsageStats=false" in arguments
    assert options["env"]["WEALTH_TRACKER_DB"] == str(db.resolve())
    assert "http://127.0.0.1:8512" in output.getvalue()
    assert not db.exists()


def test_help_is_a_small_launcher_not_a_set_of_finance_commands(capsys, monkeypatch):
    monkeypatch.setattr(
        cli.subprocess, "call", lambda *args, **kwargs: pytest.fail("Help must not start a server.")
    )
    with pytest.raises(SystemExit) as result:
        cli.main(["--help"])
    assert result.value.code == 0
    help_text = capsys.readouterr().out
    assert "--port" in help_text
    assert "--db" in help_text
    assert "--summary" in help_text
    assert "status" not in help_text
    assert "history" not in help_text
    assert "project" not in help_text
    assert "import" not in help_text


def test_invalid_port_and_failed_server_are_reported(tmp_path, monkeypatch, output):
    assert cli.main(["--port", "0"]) == 1
    assert "Port must be between" in output.getvalue()
    monkeypatch.setattr(cli.subprocess, "call", lambda *args, **kwargs: 1)
    assert cli.main(["--db", str(tmp_path / "test.db")]) == 1
    assert "Browser server exited with status 1" in output.getvalue()


def test_launcher_os_error_is_visible(monkeypatch, output):
    def launch(*args, **kwargs):
        raise OSError("Cannot start Python")

    monkeypatch.setattr(cli.subprocess, "call", launch)
    assert cli.main([]) == 1
    assert "Cannot start Python" in output.getvalue()


def test_summary_shows_saved_transfers_and_net_worth_without_starting_server(
    tmp_path, monkeypatch, output
):
    db = tmp_path / "test.db"
    save_budget(db, HouseholdBudget(date(2026, 12, 1), 3000, 2000, (BudgetItem("Bills", 1500),)))
    save_snapshot(
        db,
        date(2025, 1, 1),
        [Account("Savings", "Cash", 10000), Account("Loan", "Debt", 1000)],
    )
    monkeypatch.setattr(
        cli.subprocess,
        "call",
        lambda *args, **kwargs: pytest.fail("Summary must not start a server."),
    )
    assert cli.main(["--db", str(db), "--summary"]) == 0
    text = output.getvalue()
    assert "HOUSEHOLD BUDGET 2026-12" in text
    assert "900.00" in text
    assert "600.00" in text
    assert "2,100.00" in text
    assert "1,400.00" in text
    assert "Net worth on 2025-01-01: GBP 9,000.00" in text


def test_summary_reports_missing_data_without_creating_a_database(tmp_path, output):
    db = tmp_path / "not-created.db"
    assert cli.main(["--db", str(db), "--summary"]) == 0
    assert "No saved data yet" in output.getvalue()
    assert not db.exists()


def test_corrupt_summary_database_is_an_explicit_failure(tmp_path, output):
    db = tmp_path / "corrupt.db"
    db.write_bytes(b"not a database")
    assert cli.main(["--db", str(db), "--summary"]) == 1
    assert "[-]" in output.getvalue()
