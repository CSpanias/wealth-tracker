"""Monthly household plans, penny-exact allocations, and local persistence."""

import math
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Literal

from wealth_tracker.storage import connect, pence

ItemType = Literal["Expense", "Savings / transfer"]
SplitRule = Literal["Salary proportional", "Equal", "You only", "Partner only"]
PaymentSource = Literal["Joint account", "Outside joint account"]
ITEM_TYPES: tuple[ItemType, ...] = ("Expense", "Savings / transfer")
SPLIT_RULES: tuple[SplitRule, ...] = ("Salary proportional", "Equal", "You only", "Partner only")
PAYMENT_SOURCES: tuple[PaymentSource, ...] = ("Joint account", "Outside joint account")


def validate_amount(label: str, amount: float) -> None:
    if (
        isinstance(amount, bool)
        or not isinstance(amount, (int, float))
        or not math.isfinite(amount)
        or not 0 <= amount <= 1e9
    ):
        raise ValueError(f"{label} must be a finite amount between 0 and 1,000,000,000.")


@dataclass(frozen=True)
class BudgetItem:
    name: str
    planned: float
    split: SplitRule = "Salary proportional"
    paid_from: PaymentSource = "Joint account"
    kind: ItemType = "Expense"
    actual: float | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("Every budget item needs a name. Delete unused rows.")
        if self.split not in SPLIT_RULES:
            raise ValueError(f"Unknown split rule for {self.name}.")
        if self.paid_from not in PAYMENT_SOURCES:
            raise ValueError(f"Choose a payment source for {self.name}.")
        if self.kind not in ITEM_TYPES:
            raise ValueError(f"Choose Expense or Savings / transfer for {self.name}.")
        validate_amount(f"Planned amount for {self.name}", self.planned)
        if self.actual is not None:
            validate_amount(f"Actual amount for {self.name}", self.actual)


@dataclass(frozen=True)
class HouseholdBudget:
    month: date
    your_income: float
    partner_income: float
    items: tuple[BudgetItem, ...] = ()

    def __post_init__(self) -> None:
        if self.month.day != 1:
            raise ValueError("A budget month must use the first day of the month.")
        validate_amount("Your take-home income", self.your_income)
        validate_amount("Partner's take-home income", self.partner_income)
        names = [item.name.strip().casefold() for item in self.items]
        if len(set(names)) != len(names):
            raise ValueError("Budget item names must be unique (ignoring case and spaces).")
        if pence(self.your_income) + pence(self.partner_income) == 0:
            if any(
                item.split == "Salary proportional" and pence(item.planned) > 0
                for item in self.items
            ):
                raise ValueError(
                    "Enter take-home income before splitting costs by salary, "
                    "or choose a different split rule."
                )


@dataclass(frozen=True)
class Allocation:
    item: BudgetItem
    your_pence: int
    partner_pence: int


@dataclass(frozen=True)
class BudgetSummary:
    allocations: tuple[Allocation, ...]
    your_joint_pence: int
    partner_joint_pence: int
    your_remaining_pence: int
    partner_remaining_pence: int
    expenses_pence: int
    savings_pence: int
    actual_expenses_pence: int
    actual_expense_count: int
    expense_count: int


def calculate_budget(budget: HouseholdBudget) -> BudgetSummary:
    your_income = pence(budget.your_income)
    partner_income = pence(budget.partner_income)
    combined_income = your_income + partner_income
    allocations = []
    your_joint = partner_joint = expenses = savings = actual = recorded = count = 0
    for item in budget.items:
        total = pence(item.planned)
        if item.split == "You only":
            your_part = total
        elif item.split == "Partner only":
            your_part = 0
        else:
            numerator, denominator = (
                (1, 2) if item.split == "Equal" else (your_income, combined_income)
            )
            your_part = (
                int(
                    (Decimal(total) * numerator / denominator).quantize(
                        Decimal("1"), rounding=ROUND_HALF_UP
                    )
                )
                if total
                else 0
            )
        partner_part = total - your_part
        allocations.append(Allocation(item, your_part, partner_part))
        if item.paid_from == "Joint account":
            your_joint += your_part
            partner_joint += partner_part
        if item.kind == "Expense":
            expenses += total
            count += 1
            if item.actual is not None:
                actual += pence(item.actual)
                recorded += 1
        else:
            savings += total
    return BudgetSummary(
        tuple(allocations),
        your_joint,
        partner_joint,
        your_income - sum(a.your_pence for a in allocations),
        partner_income - sum(a.partner_pence for a in allocations),
        expenses,
        savings,
        actual,
        recorded,
        count,
    )


@contextmanager
def budget_connection(path: Path):
    with connect(path) as db:
        db.execute(
            """CREATE TABLE IF NOT EXISTS household_budgets (
                month TEXT PRIMARY KEY,
                your_income_pence INTEGER NOT NULL,
                partner_income_pence INTEGER NOT NULL
            )"""
        )
        db.execute(
            """CREATE TABLE IF NOT EXISTS budget_items (
                month TEXT NOT NULL REFERENCES household_budgets(month) ON DELETE CASCADE,
                position INTEGER NOT NULL,
                name TEXT NOT NULL,
                planned_pence INTEGER NOT NULL,
                split_rule TEXT NOT NULL,
                paid_from TEXT NOT NULL,
                kind TEXT NOT NULL,
                actual_pence INTEGER,
                PRIMARY KEY (month, position)
            )"""
        )
        yield db


def list_budget_months(path: Path) -> list[date]:
    with budget_connection(path) as db:
        return [
            date.fromisoformat(row[0])
            for row in db.execute("SELECT month FROM household_budgets ORDER BY month DESC")
        ]


def save_budget(path: Path, budget: HouseholdBudget, *, replace: bool = False) -> None:
    with budget_connection(path) as db:
        month = budget.month.isoformat()
        exists = db.execute("SELECT 1 FROM household_budgets WHERE month = ?", (month,)).fetchone()
        if exists and not replace:
            raise ValueError(
                "A budget already exists for this month. Confirm replacement to update it."
            )
        if exists:
            db.execute("DELETE FROM household_budgets WHERE month = ?", (month,))
        db.execute(
            "INSERT INTO household_budgets VALUES (?, ?, ?)",
            (month, pence(budget.your_income), pence(budget.partner_income)),
        )
        db.executemany(
            "INSERT INTO budget_items VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    month,
                    i,
                    item.name.strip(),
                    pence(item.planned),
                    item.split,
                    item.paid_from,
                    item.kind,
                    pence(item.actual) if item.actual is not None else None,
                )
                for i, item in enumerate(budget.items)
            ],
        )


def load_budget(path: Path, month: date) -> HouseholdBudget:
    with budget_connection(path) as db:
        row = db.execute(
            "SELECT your_income_pence, partner_income_pence FROM household_budgets WHERE month = ?",
            (month.isoformat(),),
        ).fetchone()
        if row is None:
            raise ValueError("No saved budget for this month.")
        items = tuple(
            BudgetItem(
                name,
                planned / 100,
                split,
                source,
                kind,
                actual / 100 if actual is not None else None,
            )
            for name, planned, split, source, kind, actual in db.execute(
                """SELECT name, planned_pence, split_rule, paid_from, kind, actual_pence
                   FROM budget_items WHERE month = ? ORDER BY position""",
                (month.isoformat(),),
            )
        )
        return HouseholdBudget(month, row[0] / 100, row[1] / 100, items)
