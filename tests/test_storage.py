from datetime import date, timedelta

import pytest

from wealth_tracker import storage
from wealth_tracker.model import Account, ContributionChange, InvestmentPlan
from wealth_tracker.storage import history, list_snapshots, load_snapshot, save_snapshot


def test_snapshot_round_trip_pence_and_signed_history(tmp_path):
    db = tmp_path / "data" / "test.db"
    day = date(2025, 1, 1)
    accounts = [
        Account("Cash", "Cash", 100.005, 10.005, 0.03, 0.02),
        Account("Pension", "Pension", 200),
        Account("Debt", "Debt", 50),
    ]
    save_snapshot(db, day, accounts, "Reviewed")
    saved = load_snapshot(db, day)
    assert saved[0] == Account("Cash", "Cash", 100.01, 10.01, 0.03, 0.02)
    assert list_snapshots(db) == [(day, "Reviewed")]
    assert history(db) == [{"Date": day, "Net worth": 250.01, "Pensions": 200}]


def test_replacement_is_explicit_and_removes_old_accounts(tmp_path):
    db = tmp_path / "test.db"
    day = date(2025, 1, 1)
    save_snapshot(db, day, [Account("Old", "Cash", 100)])
    with pytest.raises(ValueError, match="already exists"):
        save_snapshot(db, day, [Account("New", "Cash", 200)])
    assert load_snapshot(db, day)[0].name == "Old"
    save_snapshot(db, day, [Account("New", "Cash", 200)], replace=True)
    assert load_snapshot(db, day) == [Account("New", "Cash", 200)]


def test_history_is_chronological_without_carrying_forward_missing_accounts(tmp_path):
    db = tmp_path / "test.db"
    first, second = date(2025, 1, 1), date(2025, 2, 1)
    save_snapshot(db, second, [Account("New", "Cash", 500)])
    save_snapshot(db, first, [Account("Old", "Cash", 100)])
    assert [row["Net worth"] for row in history(db)] == [100, 500]
    assert [day for day, _ in list_snapshots(db)] == [second, first]


def test_rejects_future_dates_and_missing_snapshots(tmp_path):
    db = tmp_path / "test.db"
    with pytest.raises(ValueError, match="future"):
        save_snapshot(db, date.today() + timedelta(days=1), [Account("Cash", "Cash", 1)])
    with pytest.raises(ValueError, match="not found"):
        load_snapshot(db, date(2000, 1, 1))


def test_installed_database_lives_outside_disposable_tool_environment(tmp_path, monkeypatch):
    monkeypatch.delenv("WEALTH_TRACKER_DB", raising=False)
    monkeypatch.setattr(
        storage, "__file__", str(tmp_path / "tool-env" / "wealth_tracker" / "storage.py")
    )
    data_directory = tmp_path / "user-data"
    monkeypatch.setattr(storage, "user_data_path", lambda *args, **kwargs: data_directory)
    assert storage.default_database() == data_directory / "wealth.db"
    monkeypatch.setenv("WEALTH_TRACKER_DB", str(tmp_path / "explicit.db"))
    assert storage.default_database() == tmp_path / "explicit.db"


def test_source_install_preserves_existing_project_database(tmp_path, monkeypatch):
    monkeypatch.delenv("WEALTH_TRACKER_DB", raising=False)
    monkeypatch.setattr(storage, "__file__", str(tmp_path / "wealth_tracker" / "storage.py"))
    (tmp_path / "pyproject.toml").touch()
    assert storage.default_database() == tmp_path / "data" / "wealth.db"


def test_investment_plan_round_trip_update_and_duplicate_name(tmp_path):
    db = tmp_path / "test.db"
    day = date(2025, 1, 1)
    save_snapshot(db, day, [Account("Cash ISA", "Cash", 123)])
    plan = InvestmentPlan(
        " ISA ",
        day,
        1000.005,
        0.045,
        10,
        (ContributionChange(date(2026, 1, 1), 200), ContributionChange(day, 100.005)),
    )
    plan_id = storage.save_investment_plan(db, plan)
    loaded = storage.load_investment_plan(db, plan_id)
    assert loaded == InvestmentPlan(
        "ISA",
        day,
        1000.01,
        0.045,
        10,
        (ContributionChange(day, 100.01), ContributionChange(date(2026, 1, 1), 200)),
    )
    assert storage.list_investment_plans(db) == [(plan_id, "ISA")]
    with pytest.raises(ValueError, match="already exists"):
        storage.save_investment_plan(db, InvestmentPlan("isa", day, 0, 0, 1, ()))
    updated = InvestmentPlan("ISA", day, 2000, 0.03, 5, (ContributionChange(day, 50),))
    storage.save_investment_plan(db, updated, plan_id)
    assert storage.load_investment_plan(db, plan_id) == updated
    assert load_snapshot(db, day) == [Account("Cash ISA", "Cash", 123)]
    with pytest.raises(ValueError, match="not found"):
        storage.save_investment_plan(db, InvestmentPlan("Other", day, 0, 0, 1, ()), plan_id + 1)
