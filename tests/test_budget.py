from dataclasses import replace
from datetime import date

import pytest

from wealth_tracker.budget import (
    BudgetItem,
    HouseholdBudget,
    calculate_budget,
    list_budget_months,
    load_budget,
    save_budget,
)
from wealth_tracker.model import Account
from wealth_tracker.storage import load_snapshot, save_snapshot

MONTH = date(2026, 12, 1)


def test_salary_split_tracks_income_changes_and_takes_the_same_salary_percentage():
    budget = HouseholdBudget(MONTH, 3000, 2000, (BudgetItem("Shared bills", 1500),))
    summary = calculate_budget(budget)
    assert (summary.your_joint_pence, summary.partner_joint_pence) == (90000, 60000)
    assert summary.your_joint_pence / 300000 == summary.partner_joint_pence / 200000
    changed = calculate_budget(replace(budget, your_income=4000))
    assert (changed.your_joint_pence, changed.partner_joint_pence) == (100000, 50000)


def test_joint_funding_and_spending_keep_personal_costs_and_savings_separate():
    budget = HouseholdBudget(
        MONTH,
        3000,
        2000,
        (
            BudgetItem("Shared bills", 1500, actual=1500),
            BudgetItem("Groceries", 300, split="Equal", actual=280),
            BudgetItem("Your phone", 20, split="You only"),
            BudgetItem("Savings", 400, split="You only", kind="Savings / transfer", actual=400),
            BudgetItem(
                "Personal bill",
                100,
                split="You only",
                paid_from="Outside joint account",
                actual=100,
            ),
        ),
    )
    result = calculate_budget(budget)
    assert (result.your_joint_pence, result.partner_joint_pence) == (147000, 75000)
    assert (result.your_remaining_pence, result.partner_remaining_pence) == (143000, 125000)
    assert result.expenses_pence == 192000
    assert result.savings_pence == 40000
    assert result.actual_expenses_pence == 188000
    assert (result.actual_expense_count, result.expense_count) == (3, 4)


def test_penny_rounding_conserves_each_row_and_the_total_joint_funding():
    budget = HouseholdBudget(
        MONTH,
        1,
        2,
        (
            BudgetItem("Odd equal split", 0.01, split="Equal"),
            BudgetItem("Odd proportional split", 1234.57),
            BudgetItem("Partner bill", 10, split="Partner only"),
        ),
    )
    summary = calculate_budget(budget)
    assert summary.allocations[0].your_pence == 1
    assert summary.allocations[0].partner_pence == 0
    assert [a.your_pence + a.partner_pence for a in summary.allocations] == [1, 123457, 1000]
    assert summary.your_joint_pence + summary.partner_joint_pence == 124458
    assert summary.your_remaining_pence < 0


def test_zero_income_is_allowed_but_not_for_positive_proportional_costs():
    with pytest.raises(ValueError, match="Enter take-home income"):
        HouseholdBudget(MONTH, 0, 0, (BudgetItem("Bills", 1),))
    assert (
        calculate_budget(HouseholdBudget(MONTH, 0, 0, (BudgetItem("Bills", 0),))).your_joint_pence
        == 0
    )
    equal = calculate_budget(HouseholdBudget(MONTH, 0, 0, (BudgetItem("Bills", 1, split="Equal"),)))
    assert (equal.your_joint_pence, equal.partner_joint_pence) == (50, 50)
    single = calculate_budget(HouseholdBudget(MONTH, 0, 2000, (BudgetItem("Bills", 1000),)))
    assert (single.your_joint_pence, single.partner_joint_pence) == (0, 100000)


@pytest.mark.parametrize(
    "changes",
    [
        {"planned": -1},
        {"actual": float("nan")},
        {"planned": True},
        {"name": " "},
        {"split": "Guess"},
        {"paid_from": "Unknown"},
        {"kind": "Unknown"},
    ],
)
def test_invalid_budget_rows_are_rejected(changes):
    with pytest.raises(ValueError):
        BudgetItem(**({"name": "Test", "planned": 10} | changes))


def test_invalid_income_and_duplicate_names_are_rejected():
    with pytest.raises(ValueError, match="take-home income"):
        HouseholdBudget(MONTH, float("inf"), 2000)
    with pytest.raises(ValueError, match="unique"):
        HouseholdBudget(MONTH, 3000, 2000, (BudgetItem("Bills", 10), BudgetItem(" bills ", 20)))


def test_monthly_plan_round_trip_replacement_and_existing_snapshot_are_independent(tmp_path):
    db = tmp_path / "test.db"
    snapshot = [Account("Cash", "Cash", 1234.56)]
    save_snapshot(db, date(2025, 1, 1), snapshot)
    budget = HouseholdBudget(
        MONTH,
        3000.01,
        2000.02,
        (
            BudgetItem("Bills", 1500, actual=0),
            BudgetItem("Savings", 200, kind="Savings / transfer"),
        ),
    )
    save_budget(db, budget)
    assert load_budget(db, MONTH) == budget
    assert load_snapshot(db, date(2025, 1, 1)) == snapshot
    with pytest.raises(ValueError, match="already exists"):
        save_budget(db, replace(budget, your_income=4000))
    assert load_budget(db, MONTH) == budget
    replacement = replace(budget, items=(BudgetItem("New bill", 100),))
    save_budget(db, replacement, replace=True)
    assert load_budget(db, MONTH) == replacement
    next_month = replace(budget, month=date(2027, 1, 1))
    save_budget(db, next_month)
    assert list_budget_months(db) == [date(2027, 1, 1), MONTH]
    assert load_budget(db, MONTH) == replacement
    with pytest.raises(ValueError, match="No saved budget"):
        load_budget(db, date(2020, 1, 1))
