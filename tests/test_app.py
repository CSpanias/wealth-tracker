from datetime import date
from pathlib import Path

import pytest
from streamlit.dataframe_util import convert_arrow_bytes_to_pandas_df
from streamlit.testing.v1 import AppTest

from wealth_tracker import storage
from wealth_tracker.budget import BudgetItem, HouseholdBudget, load_budget, save_budget
from wealth_tracker.model import Account

APP = Path(__file__).resolve().parents[1] / "wealth_tracker" / "ui.py"


def test_empty_app_loads_and_requires_accounts(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DEFAULT_DB", tmp_path / "empty.db")
    app = AppTest.from_file(str(APP)).run()
    assert not app.exception
    assert not app.error
    app.button(key="save-snapshot").click().run()
    assert not app.exception
    assert any("at least one account" in e.value for e in app.error)


def test_saved_accounts_render_project_and_require_review_before_save(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    monkeypatch.setattr(storage, "DEFAULT_DB", db)
    storage.save_snapshot(
        db,
        date(2025, 1, 1),
        [Account("Savings", "Cash", 10000, 100, 0.03), Account("Loan", "Debt", 1000, 100, 0.06)],
    )
    app = AppTest.from_file(str(APP)).run(timeout=20)
    assert not app.exception
    assert not app.error
    metrics = {m.label: m.value for m in app.metric}
    assert metrics["Net worth"] == "£9,000.00"
    assert "Estimated net worth" in metrics
    app.slider[0].set_value(10).run()
    assert not app.exception
    assert any("Central ending net worth" in metric.label for metric in app.metric)
    app.button(key="save-snapshot").click().run()
    assert any("Review and confirm" in e.value for e in app.error)
    next(
        w
        for w in app.checkbox
        if w.label == "I have reviewed the date, balances, rates and liabilities"
    ).check()
    app.button(key="save-snapshot").click().run()
    assert any("already exists" in e.value for e in app.error)
    next(w for w in app.checkbox if w.label == "Replace an existing snapshot on this date").check()
    app.text_input[0].set_value("Reviewed update")
    app.button(key="save-snapshot").click().run()
    assert not app.exception
    assert not app.error
    assert storage.list_snapshots(db)[0][1] == "Reviewed update"


def test_overview_estimate_is_separate_from_recorded_balances(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    monkeypatch.setattr(storage, "DEFAULT_DB", db)
    today = date.today()
    as_of = date(today.year - 1, today.month, 1)
    accounts = [Account("Savings", "Cash", 1000, 100), Account("Loan", "Debt", 500, 100)]
    storage.save_snapshot(db, as_of, accounts)
    app = AppTest.from_file(str(APP)).run(timeout=20)
    assert not app.exception
    metrics = {m.label: m.value for m in app.metric}
    assert metrics["Estimated net worth"] == "£2,200.00"
    assert metrics["Net worth"] == "£500.00"
    account_tables = [table.value for table in app.dataframe if "Balance (£)" in table.value]
    assert list(account_tables[0]["Balance (£)"]) == [2200, 0]
    assert list(account_tables[1]["Balance (£)"]) == [1000, 500]
    assert storage.load_snapshot(db, as_of) == accounts


def test_saving_new_snapshot_confirms_and_selects_it(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    monkeypatch.setattr(storage, "DEFAULT_DB", db)
    today = date.today()
    old_date = date(today.year - 1, today.month, 1)
    storage.save_snapshot(db, old_date, [Account("Savings", "Cash", 1000)])
    app = AppTest.from_file(str(APP)).run(timeout=20)
    next(w for w in app.date_input if w.label == "Snapshot date").set_value(today)
    next(
        w
        for w in app.checkbox
        if w.label == "I have reviewed the date, balances, rates and liabilities"
    ).check()
    app.button(key="save-snapshot").click().run()
    assert not app.exception
    assert not app.error
    assert app.selectbox(key="snapshot-selected").value == today
    assert any(today.isoformat() in message.value for message in app.success)
    assert storage.load_snapshot(db, today) == [Account("Savings", "Cash", 1000)]


def test_investment_plan_can_be_saved_and_reloaded(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    monkeypatch.setattr(storage, "DEFAULT_DB", db)
    app = AppTest.from_file(str(APP)).run(timeout=20)
    next(w for w in app.text_input if w.label == "ISA account name").set_value("My ISA")
    next(w for w in app.number_input if w.label == "Starting balance (£)").set_value(1000)
    next(w for w in app.number_input if w.label == "Annual interest / return (%)").set_value(0.0)
    next(w for w in app.number_input if w.label == "Projection years").set_value(1)
    app.session_state["investment-changes-None"] = {
        "edited_rows": {},
        "deleted_rows": [],
        "added_rows": [{"Start date": date.today().isoformat(), "Monthly amount (£)": 100.0}],
    }
    next(w for w in app.button if w.label == "Save investment plan").click().run(timeout=20)
    assert not app.exception
    assert not app.error
    assert any("Investment plan saved" in message.value for message in app.success)
    plan_id, _ = storage.list_investment_plans(db)[0]
    assert app.selectbox(key="investment-selection").value == plan_id
    assert storage.load_investment_plan(db, plan_id).changes[0].monthly_amount == 100
    assert {m.label: m.value for m in app.metric}["Projected balance"] == "£2,200.00"
    assert storage.list_snapshots(db) == []
    next(w for w in app.number_input if w.label == "Starting balance (£)").set_value(2000)
    next(w for w in app.button if w.label == "Calculate investment projection").click().run()
    assert {m.label: m.value for m in app.metric}["Projected balance"] == "£3,200.00"
    assert storage.load_investment_plan(db, plan_id).balance == 1000
    next(w for w in app.button if w.label == "Save investment plan").click().run()
    assert not app.exception
    assert storage.load_investment_plan(db, plan_id).balance == 2000


@pytest.mark.parametrize(
    ("category", "expected", "balance"),
    [("Cash", "267,718.87", 267718.87), ("Debt", "-267,718.87", -267718.87)],
)
def test_projection_table_groups_thousands_without_changing_numeric_values(
    tmp_path, monkeypatch, category, expected, balance
):
    db = tmp_path / "test.db"
    monkeypatch.setattr(storage, "DEFAULT_DB", db)
    storage.save_snapshot(db, date(2025, 1, 1), [Account("Test", category, abs(balance))])
    app = AppTest.from_file(str(APP)).run(timeout=20)
    assert not app.exception
    table = app.dataframe[-1]
    displayed = convert_arrow_bytes_to_pandas_df(table.proto.arrow_data.styler.display_values)
    assert list(displayed.iloc[0, 1:]) == [expected, expected, "0.00", expected]
    assert table.value["Nominal net worth"].iloc[0] == balance


def test_household_plan_can_be_created_from_empty_editor(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    monkeypatch.setattr(storage, "DEFAULT_DB", db)
    app = AppTest.from_file(str(APP)).run()
    month = date.today().replace(day=1)
    next(w for w in app.number_input if w.label == "Your monthly take-home income (£)").set_value(
        3000
    )
    next(
        w for w in app.number_input if w.label == "Partner's monthly take-home income (£)"
    ).set_value(2000)
    app.session_state[f"household-items-{month}-None"] = {
        "edited_rows": {},
        "deleted_rows": [],
        "added_rows": [
            {
                "Item": "Shared bills",
                "Type": "Expense",
                "Paid from": "Joint account",
                "Split rule": "Salary proportional",
                "Planned (£)": 1500.0,
                "Actual (£)": 1400.0,
            }
        ],
    }
    app.button(key="save-budget").click().run()
    assert not app.exception
    assert not app.error
    budget = load_budget(db, month)
    assert (budget.your_income, budget.partner_income) == (3000, 2000)
    assert budget.items == (BudgetItem("Shared bills", 1500, actual=1400),)
    metrics = {m.label: m.value for m in app.metric}
    assert metrics["Your transfer"] == "£900.00"
    assert metrics["Partner's transfer"] == "£600.00"
    assert any("saved locally" in success.value for success in app.success)


def test_household_plan_updates_require_confirmation_and_new_month_clears_actuals(
    tmp_path, monkeypatch
):
    db = tmp_path / "test.db"
    monkeypatch.setattr(storage, "DEFAULT_DB", db)
    month = date.today().replace(day=1)
    save_budget(
        db, HouseholdBudget(month, 3000, 2000, (BudgetItem("Shared bills", 1500, actual=1400),))
    )
    app = AppTest.from_file(str(APP)).run()
    next(w for w in app.number_input if w.label == "Your monthly take-home income (£)").set_value(
        4000
    )
    app.button(key="calculate-budget").click().run()
    assert not app.exception
    assert {m.label: m.value for m in app.metric}["Your transfer"] == "£1,000.00"
    assert load_budget(db, month).your_income == 3000
    app.button(key="save-budget").click().run()
    assert any("already exists" in error.value for error in app.error)
    next(w for w in app.checkbox if w.label == "Replace the saved budget for this month").check()
    app.button(key="save-budget").click().run()
    assert not app.exception
    assert load_budget(db, month).your_income == 4000
    next_month = date(month.year + (month.month == 12), month.month % 12 + 1, 1)
    app.date_input(key="household-month").set_value(next_month).run()
    assert not app.exception
    assert any("Actual amounts have been cleared" in info.value for info in app.info)
    app.button(key="save-budget").click().run()
    assert not app.exception
    assert not app.error
    assert load_budget(db, next_month).items[0].actual is None
    assert load_budget(db, month).items[0].actual == 1400
