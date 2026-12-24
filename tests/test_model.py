from datetime import date

import pytest

from wealth_tracker.model import (
    Account,
    ContributionChange,
    InvestmentPlan,
    estimate_balances,
    project,
    project_investment,
    validate_accounts,
)

DAY = date(2024, 1, 31)


def test_assets_compound_at_effective_monthly_rate_with_month_end_contributions():
    points = project([Account("ISA", "Investment", 1000, 100, 0.12)], DAY, 1, 0)
    monthly = 1.12 ** (1 / 12) - 1
    expected = 1000 * 1.12 + 100 * (1.12 - 1) / monthly
    assert len(points) == 13
    assert points[0].net_worth == 1000
    assert points[-1].net_worth == pytest.approx(expected)
    assert points[1].date == date(2024, 2, 29)
    assert points[2].date == date(2024, 3, 31)


def test_debt_uses_apr_and_stops_at_zero_without_reinvesting_payments():
    points = project(
        [Account("Cash", "Cash", 100), Account("Loan", "Debt", 1000, 600, 0.12)], DAY, 1, 0
    )
    assert points[0].net_worth == -900
    assert points[1].net_worth == pytest.approx(100 - (1000 * 1.01 - 600))
    assert points[2].net_worth == 100
    assert points[-1].net_worth == 100


def test_contribution_growth_begins_after_first_year_and_real_values_discount_inflation():
    points = project([Account("Pension", "Pension", 0, 100, 0, 0.1)], DAY, 2, 0.025)
    assert points[12].net_worth == 1200
    assert points[13].net_worth == 1310
    assert points[-1].net_worth == 2520
    assert points[-1].real_net_worth == pytest.approx(2520 / 1.025**2)
    assert points[-1].pensions == 2520
    assert points[-1].non_pension_net_worth == 0


def test_scenario_shift_affects_growth_assets_but_not_cash_or_debt():
    base = [
        Account("Cash", "Cash", 1000, annual_return=0.03),
        Account("Loan", "Debt", 1000, annual_return=0.06),
    ]
    assert project(base, DAY, 1, 0) == project(base, DAY, 1, 0, 0.02)
    investments = [Account("ISA", "Investment", 1000, annual_return=0.05)]
    assert project(investments, DAY, 1, 0, 0.02)[-1].net_worth == pytest.approx(1070)
    assert project(investments, DAY, 1, 0, -0.02)[-1].net_worth == pytest.approx(1030)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"balance": float("nan")},
        {"balance": -1},
        {"monthly_flow": float("inf")},
        {"annual_return": -1},
        {"contribution_growth": float("nan")},
        {"name": " "},
        {"category": "Unknown"},
        {"category": "Debt", "annual_return": -0.01},
    ],
)
def test_invalid_accounts_are_rejected(kwargs):
    with pytest.raises(ValueError):
        Account(**({"name": "Test", "category": "Cash", "balance": 0} | kwargs))


def test_empty_and_duplicate_accounts_are_rejected():
    with pytest.raises(ValueError, match="at least one"):
        validate_accounts([])
    with pytest.raises(ValueError, match="unique"):
        validate_accounts([Account("Cash", "Cash", 1), Account(" cash ", "Cash", 2)])


def test_invalid_shifted_return_is_rejected():
    with pytest.raises(ValueError, match="above -100%"):
        project([Account("ISA", "Investment", 1, annual_return=-0.99)], DAY, 1, 0, -0.02)


def test_current_estimates_apply_completed_anniversaries_with_interest_and_debt_floor():
    accounts = [
        Account("Savings", "Cash", 1000, 100, 0.12),
        Account("Loan", "Debt", 150, 100, 0.12),
    ]
    assert estimate_balances(accounts, DAY, date(2024, 2, 28)) == [1000, 150]
    month_one = estimate_balances(accounts, DAY, date(2024, 2, 29))
    assert month_one == pytest.approx([1000 * 1.12 ** (1 / 12) + 100, 51.5])
    assert estimate_balances(accounts, DAY, date(2024, 3, 30)) == month_one
    month_two = estimate_balances(accounts, DAY, date(2024, 3, 31))
    assert month_two == pytest.approx([month_one[0] * 1.12 ** (1 / 12) + 100, 0])
    assert project(accounts, DAY, 1, 0)[2].net_worth == pytest.approx(month_two[0])


def test_current_estimates_use_saved_flow_growth_and_do_not_mutate_accounts():
    accounts = [Account("Savings", "Cash", 0, 100, 0, 0.1)]
    assert estimate_balances(accounts, DAY, date(2025, 2, 28)) == pytest.approx([1310])
    assert accounts[0].balance == 0
    with pytest.raises(ValueError, match="before the snapshot"):
        estimate_balances(accounts, DAY, date(2024, 1, 30))


def test_investment_schedule_uses_effective_dates_and_monthly_compounding():
    plan = InvestmentPlan(
        "ISA",
        DAY,
        1000,
        0.12,
        1,
        (
            ContributionChange(date(2024, 3, 1), 200),
            ContributionChange(date(2024, 2, 29), 100),
            ContributionChange(date(2024, 4, 1), 0),
        ),
    )
    points = project_investment(plan)
    rate = 1.12 ** (1 / 12)
    assert points[1].date == date(2024, 2, 29)
    assert points[1].balance == pytest.approx(1000 * rate + 100)
    assert points[2].balance == pytest.approx((1000 * rate + 100) * rate + 200)
    assert points[3].contributed == 300
    assert points[-1].contributed == 300


def test_investment_schedule_with_no_changes_and_duplicate_dates():
    plan = InvestmentPlan("ISA", DAY, 1000, 0, 1, ())
    assert project_investment(plan)[-1].balance == 1000
    assert project_investment(plan)[-1].contributed == 0
    with pytest.raises(ValueError, match="different start dates"):
        InvestmentPlan(
            "ISA",
            DAY,
            1000,
            0,
            1,
            (ContributionChange(DAY, 1), ContributionChange(DAY, 2)),
        )
    with pytest.raises(ValueError, match="Monthly contributions"):
        ContributionChange(DAY, float("nan"))


def test_investment_changes_between_payment_dates_do_not_backdate_payments():
    plan = InvestmentPlan("ISA", DAY, 0, 0, 1, (ContributionChange(date(2024, 3, 1), 100),))
    points = project_investment(plan)
    assert points[1].contributed == 0
    assert points[2].contributed == 100
