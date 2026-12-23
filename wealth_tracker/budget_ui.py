"""Simple monthly planning, independent from recorded net-worth snapshots."""

from datetime import date
from pathlib import Path

import pandas as pd
import streamlit as st

from wealth_tracker.budget import (
    ITEM_TYPES,
    PAYMENT_SOURCES,
    SPLIT_RULES,
    BudgetItem,
    HouseholdBudget,
    calculate_budget,
    list_budget_months,
    load_budget,
    save_budget,
)

ITEM = "Item"
TYPE = "Type"
PAYMENT = "Paid from"
SPLIT = "Split rule"
PLANNED = "Planned (£)"
ACTUAL = "Actual (£)"


def item_frame(items: tuple[BudgetItem, ...]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                ITEM: item.name,
                TYPE: item.kind,
                PAYMENT: item.paid_from,
                SPLIT: item.split,
                PLANNED: item.planned,
                ACTUAL: item.actual,
            }
            for item in items
        ],
        columns=[ITEM, TYPE, PAYMENT, SPLIT, PLANNED, ACTUAL],
    )


def render_budget(path: Path) -> None:
    st.subheader("What should we each transfer this month?")
    st.caption(
        "Plan shared bills, personal costs and savings in one place. "
        "No payment schedules, due dates or end dates."
    )
    saved_message = st.session_state.pop("household-saved-message", None)
    if saved_message:
        st.success(saved_message)
    months = list_budget_months(path)
    month = st.date_input("Budget month", value=date.today(), key="household-month").replace(day=1)
    st.caption(f"Planning {month:%B %Y}. Any date selects that calendar month.")
    exists = month in months
    if exists:
        seed = load_budget(path, month)
        source_key = "saved"
    else:
        earlier = next((saved for saved in months if saved < month), None)
        sources = [None, *months]
        source = st.selectbox(
            "Copy a saved month's plan",
            sources,
            index=sources.index(earlier) if earlier else 0,
            format_func=lambda value: value.strftime("%B %Y") if value else "Start empty",
            key=f"household-source-{month}",
        )
        original = load_budget(path, source) if source else None
        seed = HouseholdBudget(
            month,
            original.your_income if original else 0.0,
            original.partner_income if original else 0.0,
            tuple(
                BudgetItem(item.name, item.planned, item.split, item.paid_from, item.kind)
                for item in original.items
            )
            if original
            else (),
        )
        source_key = str(source)
        if source:
            st.info(
                f"Draft copied from {source:%B %Y}. Actual amounts have been cleared. "
                "Nothing is saved for the new month yet."
            )
    results = st.container()
    with st.expander("Edit income and monthly items", expanded=not exists):
        st.caption(
            "Use total monthly take-home income for each person. Enter full item amounts, "
            "not pre-calculated shares. For variable costs, enter a monthly allowance. "
            "Leave Actual blank until known; zero means confirmed no spending."
        )
        with st.form(f"household-form-{month}-{source_key}"):
            first, second = st.columns(2)
            your_income = first.number_input(
                "Your monthly take-home income (£)",
                min_value=0.0,
                max_value=1e9,
                value=seed.your_income,
                step=0.01,
            )
            partner_income = second.number_input(
                "Partner's monthly take-home income (£)",
                min_value=0.0,
                max_value=1e9,
                value=seed.partner_income,
                step=0.01,
            )
            edited = st.data_editor(
                item_frame(seed.items),
                num_rows="dynamic",
                hide_index=True,
                width="stretch",
                column_config={
                    ITEM: st.column_config.TextColumn(ITEM, required=True),
                    TYPE: st.column_config.SelectboxColumn(
                        TYPE, options=list(ITEM_TYPES), default="Expense", required=True
                    ),
                    PAYMENT: st.column_config.SelectboxColumn(
                        PAYMENT,
                        options=list(PAYMENT_SOURCES),
                        default="Joint account",
                        required=True,
                    ),
                    SPLIT: st.column_config.SelectboxColumn(
                        SPLIT,
                        options=list(SPLIT_RULES),
                        default="Salary proportional",
                        required=True,
                    ),
                    PLANNED: st.column_config.NumberColumn(
                        PLANNED,
                        min_value=0.0,
                        max_value=1e9,
                        step=0.01,
                        default=0.0,
                        required=True,
                    ),
                    ACTUAL: st.column_config.NumberColumn(
                        ACTUAL,
                        min_value=0.0,
                        max_value=1e9,
                        step=0.01,
                    ),
                },
                key=f"household-items-{month}-{source_key}",
            )
            replace = st.checkbox("Replace the saved budget for this month")
            preview = st.form_submit_button("Calculate transfers", key="calculate-budget")
            save = st.form_submit_button("Save monthly budget", type="primary", key="save-budget")
        try:
            budget = HouseholdBudget(
                month,
                your_income,
                partner_income,
                tuple(
                    BudgetItem(
                        row[ITEM],
                        float(row[PLANNED]),
                        row[SPLIT],
                        row[PAYMENT],
                        row[TYPE],
                        None if pd.isna(row[ACTUAL]) else float(row[ACTUAL]),
                    )
                    for row in edited.to_dict("records")
                ),
            )
        except (ValueError, TypeError) as exc:
            st.error(f"Cannot calculate this budget: {exc}")
            return
        if save:
            try:
                save_budget(path, budget, replace=replace)
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.session_state["household-saved-message"] = (
                    f"Budget for {month:%B %Y} saved locally."
                )
                st.rerun()
    with results:
        if not budget.items and not (exists or preview):
            st.info("Enter your incomes and monthly items, then calculate or save your budget.")
            return
        summary = calculate_budget(budget)
        with st.container(border=True):
            st.markdown("**Joint account transfers**")
            your, partner, joint = st.columns(3)
            your.metric("Your joint-account transfer", f"£{summary.your_joint_pence / 100:,.2f}")
            partner.metric(
                "Partner's joint-account transfer", f"£{summary.partner_joint_pence / 100:,.2f}"
            )
            joint.metric(
                "Joint account needs",
                f"£{(summary.your_joint_pence + summary.partner_joint_pence) / 100:,.2f}",
            )
        with st.container(border=True):
            st.markdown("**After all planned items**")
            your, partner, _ = st.columns(3)
            your.metric("Your planned remainder", f"£{summary.your_remaining_pence / 100:,.2f}")
            partner.metric(
                "Partner's planned remainder", f"£{summary.partner_remaining_pence / 100:,.2f}"
            )
        if summary.your_remaining_pence < 0 or summary.partner_remaining_pence < 0:
            st.warning(
                "The plan exceeds at least one person's take-home income. Review the shortfall."
            )
        if your_income + partner_income:
            share = your_income / (your_income + partner_income)
            proportional_total = sum(
                a.your_pence + a.partner_pence
                for a in summary.allocations
                if a.item.split == "Salary proportional"
            )
            income_percentage = proportional_total / 100 / (your_income + partner_income)
            st.caption(
                f"Salary-proportional rows: you cover {share:.2%}; "
                f"your partner covers {1 - share:.2%}. Together, those rows take approximately "
                f"{income_percentage:.2%} of each person's take-home income. "
                "Equal and personal rows can change the overall percentages."
            )
        st.markdown("**Monthly item breakdown**")
        rows = pd.DataFrame(
            [
                {
                    ITEM: a.item.name,
                    TYPE: a.item.kind,
                    PAYMENT: a.item.paid_from,
                    SPLIT: a.item.split,
                    PLANNED: (a.your_pence + a.partner_pence) / 100,
                    "Your share (£)": a.your_pence / 100,
                    "Partner's share (£)": a.partner_pence / 100,
                    ACTUAL: a.item.actual,
                }
                for a in summary.allocations
            ],
            columns=[
                ITEM,
                TYPE,
                PAYMENT,
                SPLIT,
                PLANNED,
                "Your share (£)",
                "Partner's share (£)",
                ACTUAL,
            ],
        )
        money_columns = [PLANNED, "Your share (£)", "Partner's share (£)", ACTUAL]
        st.dataframe(
            rows.style.format("{:,.2f}", subset=money_columns, na_rep="Not entered"),
            hide_index=True,
            width="stretch",
        )
        with st.container(border=True):
            st.markdown("**Monthly totals**")
            spending, savings, actual = st.columns(3)
            spending.metric("Planned spending", f"£{summary.expenses_pence / 100:,.2f}")
            savings.metric("Planned savings / transfers", f"£{summary.savings_pence / 100:,.2f}")
            actual.metric("Recorded spending", f"£{summary.actual_expenses_pence / 100:,.2f}")
            st.caption(
                f"Actual spending entered for {summary.actual_expense_count} of "
                f"{summary.expense_count} expense items. Savings / transfers are not spending."
            )
        st.download_button(
            "Export monthly budget (CSV)",
            rows.to_csv(index=False).encode("utf-8"),
            f"household-budget-{month:%Y-%m}.csv",
            "text/csv",
        )
        st.caption(
            "Joint transfers fund only items marked Joint account, including personal items "
            "paid through it. Remainders subtract all allocated plans, including savings and "
            "items outside the joint account. This is a monthly plan, not a transaction ledger "
            "or a reimbursement calculation. It does not update balances or projections."
        )
