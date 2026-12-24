"""Validated accounts and monthly, deterministic projections."""

import calendar
import math
from dataclasses import dataclass
from datetime import date
from typing import Literal

Category = Literal["Cash", "Investment", "Pension", "Property", "Debt"]
CATEGORIES: tuple[Category, ...] = ("Cash", "Investment", "Pension", "Property", "Debt")


@dataclass(frozen=True)
class Account:
    name: str
    category: Category
    balance: float
    monthly_flow: float = 0
    annual_return: float = 0
    contribution_growth: float = 0

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("Each account needs a name.")
        if self.category not in CATEGORIES:
            raise ValueError(f"Unknown account category: {self.category}.")
        for label, value, lower, upper in (
            ("Balance", self.balance, 0, 1e12),
            ("Monthly contribution/repayment", self.monthly_flow, 0, 1e9),
            ("Annual return", self.annual_return, -0.99, 1),
            ("Annual contribution growth", self.contribution_growth, -0.99, 1),
        ):
            if not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError(f"{label} must be a finite number.")
            if not lower <= value <= upper:
                raise ValueError(f"{label} must be between {lower:g} and {upper:g}.")
        if self.category == "Debt" and self.annual_return < 0:
            raise ValueError("Debt APR cannot be negative.")

    @property
    def signed_balance(self) -> float:
        return -self.balance if self.category == "Debt" else self.balance


def validate_accounts(accounts: list[Account]) -> None:
    if not accounts:
        raise ValueError("Add at least one account.")
    names = [a.name.strip().casefold() for a in accounts]
    if len(set(names)) != len(names):
        raise ValueError("Account names must be unique (ignoring case and surrounding spaces).")


@dataclass(frozen=True)
class ProjectionPoint:
    date: date
    net_worth: float
    real_net_worth: float
    pensions: float
    non_pension_net_worth: float


def _monthly_rates(accounts: list[Account], growth_shift: float = 0) -> list[float]:
    rates = []
    for account in accounts:
        annual = account.annual_return
        if account.category in ("Investment", "Pension", "Property"):
            annual += growth_shift
        if annual <= -1:
            raise ValueError(f"Scenario return for {account.name} must be above -100%.")
        rates.append(annual / 12 if account.category == "Debt" else (1 + annual) ** (1 / 12) - 1)
    return rates


def _advance_balances(
    accounts: list[Account], balances: list[float], rates: list[float], month: int
) -> None:
    for i, account in enumerate(accounts):
        flow = account.monthly_flow * (1 + account.contribution_growth) ** ((month - 1) // 12)
        grown = balances[i] * (1 + rates[i])
        balances[i] = max(0, grown - flow) if account.category == "Debt" else grown + flow


def _month_date(as_of: date, month: int) -> date:
    offset = as_of.year * 12 + as_of.month - 1 + month
    year, zero_month = divmod(offset, 12)
    return date(year, zero_month + 1, min(as_of.day, calendar.monthrange(year, zero_month + 1)[1]))


@dataclass(frozen=True)
class ContributionChange:
    start: date
    monthly_amount: float

    def __post_init__(self) -> None:
        if not isinstance(self.start, date):
            raise ValueError("Every contribution change needs a start date.")
        if (
            isinstance(self.monthly_amount, bool)
            or not isinstance(self.monthly_amount, (int, float))
            or not math.isfinite(self.monthly_amount)
            or not 0 <= self.monthly_amount <= 1e9
        ):
            raise ValueError("Monthly contributions must be between £0 and £1,000,000,000.")


@dataclass(frozen=True)
class InvestmentPlan:
    name: str
    as_of: date
    balance: float
    annual_return: float
    years: int
    changes: tuple[ContributionChange, ...]

    def __post_init__(self) -> None:
        Account(self.name, "Investment", self.balance, annual_return=self.annual_return)
        if not isinstance(self.as_of, date):
            raise ValueError("Choose a starting balance date.")
        if (
            isinstance(self.years, bool)
            or not isinstance(self.years, int)
            or not 1 <= self.years <= 60
        ):
            raise ValueError("Projection length must be between 1 and 60 years.")
        if self.as_of.year + self.years > date.max.year:
            raise ValueError("The projection end date is outside the supported date range.")
        starts = [change.start for change in self.changes]
        if len(set(starts)) != len(starts):
            raise ValueError("Contribution changes must have different start dates.")


@dataclass(frozen=True)
class InvestmentPoint:
    date: date
    balance: float
    contributed: float


def project_investment(plan: InvestmentPlan) -> list[InvestmentPoint]:
    changes = sorted(plan.changes, key=lambda change: change.start)
    rate = (1 + plan.annual_return) ** (1 / 12) - 1
    balance = plan.balance
    contributed = 0.0
    points = [InvestmentPoint(plan.as_of, balance, contributed)]
    change_index = 0
    amount = 0.0
    for month in range(1, plan.years * 12 + 1):
        day = _month_date(plan.as_of, month)
        while change_index < len(changes) and changes[change_index].start <= day:
            amount = changes[change_index].monthly_amount
            change_index += 1
        balance = balance * (1 + rate) + amount
        contributed += amount
        points.append(InvestmentPoint(day, balance, contributed))
    return points


def estimate_balances(accounts: list[Account], as_of: date, today: date) -> list[float]:
    """Estimate balances after completed monthly anniversaries, without saving them."""
    validate_accounts(accounts)
    if today < as_of:
        raise ValueError("Estimate date cannot be before the snapshot.")
    months = (today.year - as_of.year) * 12 + today.month - as_of.month
    if _month_date(as_of, months) > today:
        months -= 1
    balances = [account.balance for account in accounts]
    rates = _monthly_rates(accounts)
    for month in range(1, months + 1):
        _advance_balances(accounts, balances, rates, month)
    return balances


def project(
    accounts: list[Account],
    as_of: date,
    years: int,
    inflation: float,
    growth_shift: float = 0,
) -> list[ProjectionPoint]:
    validate_accounts(accounts)
    if not isinstance(years, int) or not 1 <= years <= 60:
        raise ValueError("Projection length must be between 1 and 60 years.")
    if not math.isfinite(inflation) or not -0.05 <= inflation <= 0.25:
        raise ValueError("Inflation must be between -5% and 25%.")
    if not math.isfinite(growth_shift) or not -0.5 <= growth_shift <= 0.5:
        raise ValueError("Scenario shift must be between -50 and 50 percentage points.")
    rates = _monthly_rates(accounts, growth_shift)

    balances = [a.balance for a in accounts]
    points = []
    for month in range(years * 12 + 1):
        if month:
            _advance_balances(accounts, balances, rates, month)
        point_date = _month_date(as_of, month)
        net = sum(
            -balance if a.category == "Debt" else balance
            for a, balance in zip(accounts, balances, strict=True)
        )
        pensions = sum(
            balance
            for a, balance in zip(accounts, balances, strict=True)
            if a.category == "Pension"
        )
        points.append(
            ProjectionPoint(
                point_date, net, net / (1 + inflation) ** (month / 12), pensions, net - pensions
            )
        )
    return points
