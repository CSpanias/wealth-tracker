"""Packaged Streamlit dashboard, launched by wealth-tracker ui."""

import hashlib
import sqlite3
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import streamlit as st

from wealth_tracker.budget_ui import render_budget
from wealth_tracker.model import (
    CATEGORIES,
    Account,
    ContributionChange,
    InvestmentPlan,
    estimate_balances,
    project,
    project_investment,
    validate_accounts,
)
from wealth_tracker.storage import (
    DEFAULT_DB,
    history,
    list_investment_plans,
    list_snapshots,
    load_investment_plan,
    load_snapshot,
    save_investment_plan,
    save_snapshot,
)
from wealth_tracker.workbook import preview_workbook

NAME = "Account"
CATEGORY = "Category"
BALANCE = "Balance (£)"
FLOW = "Monthly contribution / repayment (£)"
RETURN = "Annual return / APR (%)"
GROWTH = "Annual contribution / repayment growth (%)"


def account_frame(accounts: list[Account]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                NAME: a.name,
                CATEGORY: a.category,
                BALANCE: a.balance,
                FLOW: a.monthly_flow,
                RETURN: a.annual_return * 100,
                GROWTH: a.contribution_growth * 100,
            }
            for a in accounts
        ],
        columns=[NAME, CATEGORY, BALANCE, FLOW, RETURN, GROWTH],
    )


def frame_accounts(frame: pd.DataFrame) -> list[Account]:
    accounts = []
    for row in frame.to_dict("records"):
        if not isinstance(row[NAME], str) or not row[NAME].strip():
            raise ValueError("Every row needs an account name. Delete unused rows.")
        accounts.append(
            Account(
                row[NAME],
                row[CATEGORY],
                float(row[BALANCE]),
                float(row[FLOW]),
                float(row[RETURN]) / 100,
                float(row[GROWTH]) / 100,
            )
        )
    validate_accounts(accounts)
    return accounts


def render_investments(path: Path) -> None:
    st.subheader("ISA savings and investments")
    st.caption(
        "Plan each account separately. These saved plans do not change snapshots, "
        "the Overview or household budget."
    )
    plans = list_investment_plans(path)
    labels = dict(plans)
    saved_selection = st.session_state.pop("investment-saved-selection", None)
    if saved_selection is not None:
        st.session_state["investment-selection"] = saved_selection
    selected = st.selectbox(
        "Investment plan",
        [None, *labels],
        format_func=lambda value: labels[value] if value is not None else "Create a new plan",
        key="investment-selection",
    )
    saved = load_investment_plan(path, selected) if selected is not None else None
    saved_message = st.session_state.pop("investment-saved-message", None)
    if saved_message:
        st.success(saved_message)
    with st.form(f"investment-form-{selected}"):
        name = st.text_input("ISA account name", value=saved.name if saved else "")
        first, second = st.columns(2)
        as_of = first.date_input(
            "Starting balance date", value=saved.as_of if saved else date.today()
        )
        balance = second.number_input(
            "Starting balance (£)",
            min_value=0.0,
            max_value=1e12,
            value=saved.balance if saved else 0.0,
            step=0.01,
        )
        first, second = st.columns(2)
        annual_return = first.number_input(
            "Annual interest / return (%)",
            min_value=-99.0,
            max_value=100.0,
            value=saved.annual_return * 100 if saved else 0.0,
            step=0.1,
        )
        years = second.number_input(
            "Projection years",
            min_value=1,
            max_value=60,
            value=saved.years if saved else 10,
        )
        st.markdown("**Monthly contribution changes**")
        st.caption(
            "Each amount applies from its start date until the next change. "
            "Before the first change the contribution is £0. Enter £0 to stop payments."
        )
        changes_frame = pd.DataFrame(
            [
                {"Start date": change.start, "Monthly amount (£)": change.monthly_amount}
                for change in (saved.changes if saved else ())
            ],
            columns=["Start date", "Monthly amount (£)"],
        )
        changes_frame["Start date"] = pd.Series(
            [change.start for change in (saved.changes if saved else ())], dtype="datetime64[ms]"
        )
        changes_frame["Monthly amount (£)"] = changes_frame["Monthly amount (£)"].astype(float)
        edited_changes = st.data_editor(
            changes_frame,
            num_rows="dynamic",
            hide_index=True,
            width="stretch",
            column_config={
                "Start date": st.column_config.DateColumn("Start date", required=True),
                "Monthly amount (£)": st.column_config.NumberColumn(
                    "Monthly amount (£)", min_value=0.0, max_value=1e9, step=0.01, required=True
                ),
            },
            key=f"investment-changes-{selected}",
        )
        preview = st.form_submit_button("Calculate investment projection")
        save = st.form_submit_button("Save investment plan", type="primary")
    if not saved and not (preview or save):
        st.info("Enter an account and calculate or save its plan.")
        return
    try:
        changes = []
        for row in edited_changes.to_dict("records"):
            start = row["Start date"]
            if pd.isna(start) or not isinstance(start, (date, datetime)):
                raise ValueError("Every contribution change needs a start date.")
            if isinstance(start, datetime):
                start = start.date()
            if pd.isna(row["Monthly amount (£)"]):
                raise ValueError("Every contribution change needs a monthly amount.")
            changes.append(ContributionChange(start, float(row["Monthly amount (£)"])))
        plan = InvestmentPlan(name, as_of, balance, annual_return / 100, int(years), tuple(changes))
        if save:
            plan_id = save_investment_plan(path, plan, selected)
            st.session_state["investment-saved-selection"] = plan_id
            st.session_state["investment-saved-message"] = "Investment plan saved locally."
            st.rerun()
        points = project_investment(plan)
    except (ValueError, TypeError) as exc:
        st.error(f"Cannot use this investment plan: {exc}")
        return
    st.caption(
        "The annual rate is a constant effective rate after fees. Interest compounds monthly; "
        "contributions are added on each monthly anniversary of the starting date, using "
        "the amount in effect on that day. Short months use their last day."
    )
    final = points[-1]
    first, second, third = st.columns(3)
    first.metric("Projected balance", f"£{final.balance:,.2f}")
    second.metric("Contributions", f"£{final.contributed:,.2f}")
    third.metric("Estimated growth", f"£{final.balance - plan.balance - final.contributed:,.2f}")
    chart = pd.DataFrame(
        {"Date": [p.date for p in points], "Projected balance": [p.balance for p in points]}
    ).set_index("Date")
    st.line_chart(chart, y_label="GBP")
    detail = pd.DataFrame(
        [
            {"Date": p.date, "Projected balance (£)": p.balance, "Contributions (£)": p.contributed}
            for p in points
        ]
    )
    with st.expander("Monthly projection"):
        st.dataframe(
            detail.style.format(
                {column: "{:,.2f}" for column in detail.columns if column != "Date"}
            ),
            hide_index=True,
            width="stretch",
        )
        st.download_button(
            "Export investment projection (CSV)",
            detail.to_csv(index=False).encode("utf-8"),
            "investment-projection.csv",
            "text/csv",
        )
    st.warning(
        "Illustration only, not financial advice. Returns can change or be negative. "
        "Inflation, taxes, ISA allowances and withdrawals are not modelled."
    )


def main() -> None:
    st.title("Wealth Tracker")
    st.caption("Your household budget. Your wealth. Your plans.")
    st.sidebar.header("Local workspace")
    st.sidebar.caption(
        "GBP only. The workbook is read locally and never modified. "
        "Budgets and snapshots live in a local SQLite database, excluded from Git."
    )
    snapshots = list_snapshots(DEFAULT_DB)
    dates = [day for day, _ in snapshots]
    saved_selection = st.session_state.pop("snapshot-saved-selection", None)
    if saved_selection is not None:
        st.session_state["snapshot-selected"] = saved_selection
    selected = st.sidebar.selectbox(
        "Snapshot to view / copy",
        dates,
        format_func=lambda d: d.isoformat(),
        index=0 if dates else None,
        key="snapshot-selected",
    )
    if selected:
        base = load_snapshot(DEFAULT_DB, selected)
        st.sidebar.caption(dict(snapshots)[selected] or "No snapshot note.")
    else:
        base = []
    draft_date = selected or date.today()
    editor_key = f"accounts-{selected}"
    imported = False

    with st.sidebar.expander("Import workbook", expanded=not dates):
        upload = st.file_uploader("Budgeting workbook (.xlsx)", type=["xlsx"])
        if upload:
            try:
                content = upload.getvalue()
                preview = preview_workbook(content)
            except ValueError as exc:
                st.error(str(exc))
            else:
                imported = st.checkbox("Use this import as the editor draft", value=True)
                if imported:
                    base = preview.accounts
                    draft_date = preview.as_of
                    editor_key = f"import-{hashlib.sha256(content).hexdigest()}"
                    for message in preview.warnings:
                        st.warning(message)
                    st.caption("Preview only. Nothing is saved until you confirm below.")

    household, overview, editor, investments, scenarios = st.tabs(
        ["Household budget", "Overview", "Accounts & snapshots", "ISA investments", "Projections"]
    )
    with overview:
        if selected:
            saved_accounts = load_snapshot(DEFAULT_DB, selected)
            balances = estimate_balances(saved_accounts, selected, date.today())
            estimated_assets = sum(
                balance
                for a, balance in zip(saved_accounts, balances, strict=True)
                if a.category != "Debt"
            )
            estimated_debt = sum(
                balance
                for a, balance in zip(saved_accounts, balances, strict=True)
                if a.category == "Debt"
            )
            estimated_net = estimated_assets - estimated_debt
            st.subheader("Estimated balances today")
            st.caption(
                f"Estimated from the {selected.isoformat()} snapshot using its saved monthly "
                "amounts and rates. A month is applied on each monthly anniversary. "
                "These are estimates, not verified balances or recorded history."
            )
            c1, c2, c3 = st.columns(3)
            c1.metric("Estimated net worth", f"£{estimated_net:,.2f}")
            c2.metric("Estimated assets", f"£{estimated_assets:,.2f}")
            c3.metric("Estimated liabilities", f"£{estimated_debt:,.2f}")
            estimate_frame = account_frame(saved_accounts)[[NAME, CATEGORY, BALANCE]]
            estimate_frame[BALANCE] = balances
            st.dataframe(
                estimate_frame.style.format({BALANCE: "{:,.2f}"}),
                hide_index=True,
                width="stretch",
            )
            st.caption(
                "Update monthly contributions, repayments and annual interest or returns in "
                "Accounts & snapshots, then save a reviewed snapshot. Budget items are not linked."
            )
            st.subheader("Recorded snapshot")
            net = sum(a.signed_balance for a in saved_accounts)
            assets = sum(a.balance for a in saved_accounts if a.category != "Debt")
            debt = sum(a.balance for a in saved_accounts if a.category == "Debt")
            c1, c2, c3 = st.columns(3)
            c1.metric("Net worth", f"£{net:,.2f}")
            c2.metric("Assets (including pensions and property)", f"£{assets:,.2f}")
            c3.metric("Liabilities", f"£{debt:,.2f}")
            st.caption(f"Recorded snapshot: {selected.isoformat()}. Forecasts are not history.")
            recorded_accounts = account_frame(saved_accounts)[[NAME, CATEGORY, BALANCE]]
            st.dataframe(
                recorded_accounts.style.format({BALANCE: "{:,.2f}"}),
                hide_index=True,
                width="stretch",
            )
            recorded = pd.DataFrame(history(DEFAULT_DB)).set_index("Date")
            if len(recorded) > 1:
                st.subheader("Recorded net-worth history")
                st.line_chart(recorded[["Net worth", "Pensions"]], y_label="GBP")
                st.caption("Lines connect saved snapshots, not daily observations.")
            else:
                st.info("Save a second dated snapshot to start your historical chart.")
            st.download_button(
                "Export recorded history (CSV)",
                recorded.to_csv().encode("utf-8"),
                "wealth-history.csv",
                "text/csv",
            )
        else:
            st.info(
                "Start in Accounts & snapshots. Add accounts or upload your workbook "
                "in the sidebar, review the draft, then save your first snapshot."
            )

    with editor:
        st.subheader("A complete picture, one date at a time")
        st.caption(
            "Enter positive balances for every account, including debts. Debts are subtracted "
            "automatically. Use only your ownership share of property and mortgage balances. "
            "Rates are nominal, after fees; debt rates are APR. Monthly flows are new money "
            "from outside these accounts, or debt repayments, not transfers between accounts."
        )
        if imported:
            st.info("Editing a workbook import preview. Review the sidebar warnings before saving.")
        with st.form(f"snapshot-{editor_key}"):
            as_of = st.date_input("Snapshot date", value=draft_date)
            edited = st.data_editor(
                account_frame(base),
                num_rows="dynamic",
                hide_index=True,
                width="stretch",
                column_config={
                    CATEGORY: st.column_config.SelectboxColumn(
                        CATEGORY, options=list(CATEGORIES), required=True, default="Cash"
                    ),
                    NAME: st.column_config.TextColumn(NAME, required=True),
                    BALANCE: st.column_config.NumberColumn(
                        BALANCE,
                        min_value=0.0,
                        max_value=1e12,
                        default=0.0,
                        step=0.01,
                        required=True,
                    ),
                    FLOW: st.column_config.NumberColumn(
                        FLOW, min_value=0.0, max_value=1e9, default=0.0, step=0.01, required=True
                    ),
                    RETURN: st.column_config.NumberColumn(
                        RETURN, min_value=-99.0, max_value=100.0, default=0.0, required=True
                    ),
                    GROWTH: st.column_config.NumberColumn(
                        GROWTH, min_value=-99.0, max_value=100.0, default=0.0, required=True
                    ),
                },
                key=editor_key,
            )
            note = st.text_input("Snapshot note", placeholder="For example: month-end balances")
            replace = st.checkbox("Replace an existing snapshot on this date")
            reviewed = st.checkbox("I have reviewed the date, balances, rates and liabilities")
            save = st.form_submit_button("Save snapshot", type="primary", key="save-snapshot")
            preview_changes = st.form_submit_button("Preview projections without saving")
        saved_message = st.session_state.pop("snapshot-saved-message", None)
        if saved_message:
            st.success(saved_message)
        accounts = None
        try:
            if len(edited):
                accounts = frame_accounts(edited)
            elif save or preview_changes:
                raise ValueError("Add at least one account.")
        except (ValueError, TypeError) as exc:
            st.error(f"Cannot use this draft: {exc}")
        if save and accounts:
            if not reviewed:
                st.error("Review and confirm the snapshot before saving.")
            else:
                try:
                    save_snapshot(DEFAULT_DB, as_of, accounts, note, replace=replace)
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    st.session_state["snapshot-saved-selection"] = as_of
                    st.session_state["snapshot-saved-message"] = (
                        f"Snapshot for {as_of.isoformat()} saved locally and selected."
                    )
                    st.rerun()

    with household:
        render_budget(DEFAULT_DB)

    with investments:
        render_investments(DEFAULT_DB)

    with scenarios:
        st.subheader("What could the future look like?")
        st.caption(
            "Uses the account draft last submitted in Accounts & snapshots, or the selected "
            "snapshot. Change account assumptions there and click "
            "Preview projections without saving."
        )
        if not accounts:
            st.info("Add valid accounts to explore future scenarios.")
            return
        if as_of > date.today():
            st.error("Choose a snapshot date no later than today before projecting.")
            return
        c1, c2, c3 = st.columns(3)
        years = c1.slider("Years ahead", 1, 60, 30)
        inflation = c2.number_input(
            "Annual inflation (%)", min_value=-5.0, max_value=25.0, value=2.5, step=0.25
        )
        spread = c3.number_input(
            "Lower / higher growth shift (percentage points)",
            min_value=0.0,
            max_value=10.0,
            value=2.0,
            step=0.5,
        )
        st.caption(
            f"Starting date: {as_of.isoformat()}. "
            "All rates are editable assumptions, not predictions. "
            "The growth shift affects investments, pensions and property, not cash or debt APR."
        )
        try:
            paths = {
                name: project(accounts, as_of, years, inflation / 100, shift / 100)
                for name, shift in [
                    ("Lower growth", -spread),
                    ("Central", 0),
                    ("Higher growth", spread),
                ]
            }
        except ValueError as exc:
            st.error(str(exc))
            return
        real = st.toggle("Show in snapshot-date purchasing power", value=True)
        chart = pd.DataFrame(
            {
                name: [p.real_net_worth if real else p.net_worth for p in points]
                for name, points in paths.items()
            },
            index=pd.Index([p.date for p in paths["Central"]], name="Date"),
        )
        st.line_chart(chart, y_label="GBP (inflation adjusted)" if real else "GBP (nominal)")
        central = paths["Central"][-1]
        c1, c2 = st.columns(2)
        c1.metric("Central ending net worth (nominal)", f"£{central.net_worth:,.0f}")
        c2.metric(
            "Central ending net worth (snapshot-date purchasing power)",
            f"£{central.real_net_worth:,.0f}",
        )
        detail = pd.DataFrame(
            [
                {
                    "Date": p.date,
                    "Nominal net worth": p.net_worth,
                    "Inflation-adjusted net worth": p.real_net_worth,
                    "Pensions (nominal)": p.pensions,
                    "Non-pension net worth (nominal)": p.non_pension_net_worth,
                }
                for p in paths["Central"][::12]
            ]
        )
        with st.expander("Annual central projection"):
            st.dataframe(
                detail.style.format("{:,.2f}", subset=detail.columns.drop("Date")),
                hide_index=True,
                width="stretch",
            )
            st.download_button(
                "Export annual projection (CSV)",
                detail.to_csv(index=False).encode("utf-8"),
                "wealth-projection.csv",
                "text/csv",
            )
        st.warning(
            "Illustrations, not financial advice or probability ranges. Returns are constant; "
            "markets are not. Taxes, ISA limits, pension access rules, student-loan write-offs, "
            "mortgage rate changes and future spending are not modelled. Property is not liquid. "
            "No withdrawals or retirement drawdown are assumed. Unused debt repayments are not "
            "automatically reinvested."
        )
        with st.expander("How the calculations work"):
            st.markdown(
                "- Assets compound at the effective monthly equivalent of the annual return.\n"
                "- Debts accrue interest at APR divided by twelve, then payments are applied.\n"
                "- Monthly flows occur at month-end and increase on each anniversary.\n"
                "- Debt balances stop at zero. Payments do not create a positive asset balance.\n"
                "- Real net worth discounts nominal wealth by inflation since the snapshot.\n"
                "- Convert a real return to nominal using `(1 + real) * (1 + inflation) - 1`.\n"
                "- Contributions and repayments must be funded externally. Existing cash is not "
                "automatically reduced."
            )


def run() -> None:
    st.set_page_config(page_title="Wealth Tracker", page_icon="🌱", layout="wide")
    try:
        main()
    except (sqlite3.Error, OSError) as exc:
        st.error(f"Local storage is unavailable: {exc}. Check database location and permissions.")
        st.stop()


if __name__ == "__main__":
    run()
