from datetime import date
from io import StringIO

import pytest
from rich.console import Console

from wealth_tracker import cli
from wealth_tracker.model import Account
from wealth_tracker.storage import list_snapshots, save_snapshot
from wealth_tracker.workbook import ImportPreview


@pytest.fixture
def output(monkeypatch):
    buffer = StringIO()
    console = Console(file=buffer, width=140, color_system=None)
    monkeypatch.setattr(cli, "console", console)
    monkeypatch.setattr(cli, "error_console", console)
    return buffer


def test_terminal_status_history_and_projections_share_saved_data(tmp_path, output):
    db = tmp_path / "test.db"
    save_snapshot(
        db,
        date(2025, 1, 1),
        [Account("[literal name]", "Cash", 10000), Account("Loan", "Debt", 1000, 100)],
    )
    for command in [["status"], ["history"], ["project", "--years", "1", "--inflation", "0"]]:
        assert cli.main(["--db", str(db), *command]) == 0
    text = output.getvalue()
    assert "[SNAPSHOT 2025-01-01]" in text
    assert "[literal name]" in text
    assert "9,000.00" in text
    assert "2026-01-01" in text
    assert "10,000" in text
    assert "[RECORDED HISTORY]" in text


def test_import_preview_and_declined_confirmation_do_not_save(tmp_path, monkeypatch, output):
    workbook = tmp_path / "input.xlsx"
    workbook.write_bytes(b"synthetic")
    db = tmp_path / "test.db"
    monkeypatch.setattr(
        cli,
        "preview_workbook",
        lambda _: ImportPreview(
            date(2025, 1, 1), [Account("Cash", "Cash", 123)], ("Review rates",)
        ),
    )
    assert cli.main(["--db", str(db), "import", str(workbook)]) == 0
    assert not db.exists()
    monkeypatch.setattr(cli.Confirm, "ask", lambda *args, **kwargs: False)
    assert cli.main(["--db", str(db), "import", str(workbook), "--save"]) == 0
    assert not db.exists()
    monkeypatch.setattr(cli.Confirm, "ask", lambda *args, **kwargs: True)
    assert cli.main(["--db", str(db), "import", str(workbook), "--save"]) == 0
    assert list_snapshots(db)[0][0] == date(2025, 1, 1)


@pytest.mark.parametrize(
    "arguments, message",
    [
        (["status"], "No saved snapshots"),
        (["history"], "No recorded history"),
        (["project", "--spread", "-1"], "Scenario spread"),
        (["import", "missing.xlsx", "--replace"], "--replace requires --save"),
        (["import", "missing.xlsx"], "missing.xlsx"),
        (["ui", "--port", "0"], "Port must be"),
    ],
)
def test_terminal_errors_are_visible_and_nonzero(tmp_path, output, arguments, message):
    assert cli.main(["--db", str(tmp_path / "test.db"), *arguments]) == 1
    assert "[-]" in output.getvalue()
    assert message in output.getvalue()
