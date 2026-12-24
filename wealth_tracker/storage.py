"""SQLite persistence for complete, dated snapshots. Money is stored in pence."""

import os
import sqlite3
from contextlib import contextmanager
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from platformdirs import user_data_path

from wealth_tracker.model import Account, ContributionChange, InvestmentPlan, validate_accounts


def default_database() -> Path:
    override = os.environ.get("WEALTH_TRACKER_DB")
    if override is not None:
        return Path(override).expanduser().resolve()
    project = Path(__file__).resolve().parent.parent
    if (project / "pyproject.toml").is_file():
        return project / "data" / "wealth.db"
    return user_data_path("wealth-tracker", appauthor=False) / "wealth.db"


DEFAULT_DB = default_database()


@contextmanager
def connect(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        with connection:
            connection.execute(
                """CREATE TABLE IF NOT EXISTS snapshots (
                    as_of TEXT PRIMARY KEY,
                    note TEXT NOT NULL
                )"""
            )
            connection.execute(
                """CREATE TABLE IF NOT EXISTS accounts (
                    as_of TEXT NOT NULL REFERENCES snapshots(as_of) ON DELETE CASCADE,
                    position INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    category TEXT NOT NULL,
                    balance_pence INTEGER NOT NULL,
                    flow_pence INTEGER NOT NULL,
                    annual_return REAL NOT NULL,
                    contribution_growth REAL NOT NULL,
                    PRIMARY KEY (as_of, position)
                )"""
            )
            yield connection
    finally:
        connection.close()


def pence(value: float) -> int:
    return int((Decimal(str(value)) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


@contextmanager
def investment_connection(path: Path):
    with connect(path) as db:
        db.execute(
            """CREATE TABLE IF NOT EXISTS investment_plans (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                as_of TEXT NOT NULL,
                balance_pence INTEGER NOT NULL,
                annual_return REAL NOT NULL,
                years INTEGER NOT NULL
            )"""
        )
        db.execute(
            """CREATE TABLE IF NOT EXISTS investment_changes (
                plan_id INTEGER NOT NULL REFERENCES investment_plans(id) ON DELETE CASCADE,
                start_date TEXT NOT NULL,
                amount_pence INTEGER NOT NULL,
                PRIMARY KEY (plan_id, start_date)
            )"""
        )
        yield db


def list_investment_plans(path: Path) -> list[tuple[int, str]]:
    with investment_connection(path) as db:
        return list(
            db.execute("SELECT id, name FROM investment_plans ORDER BY name COLLATE NOCASE")
        )


def load_investment_plan(path: Path, plan_id: int) -> InvestmentPlan:
    with investment_connection(path) as db:
        row = db.execute(
            "SELECT name, as_of, balance_pence, annual_return, years "
            "FROM investment_plans WHERE id = ?",
            (plan_id,),
        ).fetchone()
        if row is None:
            raise ValueError("Investment plan not found.")
        changes = tuple(
            ContributionChange(date.fromisoformat(start), amount / 100)
            for start, amount in db.execute(
                "SELECT start_date, amount_pence FROM investment_changes "
                "WHERE plan_id = ? ORDER BY start_date",
                (plan_id,),
            )
        )
        return InvestmentPlan(
            row[0], date.fromisoformat(row[1]), row[2] / 100, row[3], row[4], changes
        )


def save_investment_plan(path: Path, plan: InvestmentPlan, plan_id: int | None = None) -> int:
    with investment_connection(path) as db:
        for existing_id, name in db.execute("SELECT id, name FROM investment_plans"):
            if existing_id != plan_id and name.strip().casefold() == plan.name.strip().casefold():
                raise ValueError("An investment plan with this name already exists.")
        values = (
            plan.name.strip(),
            plan.as_of.isoformat(),
            pence(plan.balance),
            plan.annual_return,
            plan.years,
        )
        if plan_id is None:
            cursor = db.execute(
                "INSERT INTO investment_plans (name, as_of, balance_pence, annual_return, years) "
                "VALUES (?, ?, ?, ?, ?)",
                values,
            )
            plan_id = cursor.lastrowid
            if plan_id is None:
                raise sqlite3.DatabaseError("Could not retrieve the saved investment plan ID.")
        else:
            cursor = db.execute(
                "UPDATE investment_plans SET name = ?, as_of = ?, balance_pence = ?, "
                "annual_return = ?, years = ? WHERE id = ?",
                (*values, plan_id),
            )
            if cursor.rowcount != 1:
                raise ValueError("Investment plan not found.")
            db.execute("DELETE FROM investment_changes WHERE plan_id = ?", (plan_id,))
        db.executemany(
            "INSERT INTO investment_changes VALUES (?, ?, ?)",
            [
                (plan_id, change.start.isoformat(), pence(change.monthly_amount))
                for change in plan.changes
            ],
        )
        return plan_id


def save_snapshot(
    path: Path, as_of: date, accounts: list[Account], note: str = "", *, replace: bool = False
) -> None:
    validate_accounts(accounts)
    if as_of > date.today():
        raise ValueError("Historical snapshots cannot be dated in the future.")
    with connect(path) as db:
        exists = db.execute(
            "SELECT 1 FROM snapshots WHERE as_of = ?", (as_of.isoformat(),)
        ).fetchone()
        if exists and not replace:
            raise ValueError(
                "A snapshot already exists on this date. Confirm replacement to update it."
            )
        if exists:
            db.execute("DELETE FROM snapshots WHERE as_of = ?", (as_of.isoformat(),))
        db.execute("INSERT INTO snapshots VALUES (?, ?)", (as_of.isoformat(), note))
        db.executemany(
            "INSERT INTO accounts VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    as_of.isoformat(),
                    i,
                    a.name.strip(),
                    a.category,
                    pence(a.balance),
                    pence(a.monthly_flow),
                    a.annual_return,
                    a.contribution_growth,
                )
                for i, a in enumerate(accounts)
            ],
        )


def list_snapshots(path: Path) -> list[tuple[date, str]]:
    with connect(path) as db:
        return [
            (date.fromisoformat(day), note)
            for day, note in db.execute("SELECT as_of, note FROM snapshots ORDER BY as_of DESC")
        ]


def load_snapshot(path: Path, as_of: date) -> list[Account]:
    with connect(path) as db:
        found = db.execute(
            "SELECT 1 FROM snapshots WHERE as_of = ?", (as_of.isoformat(),)
        ).fetchone()
        if not found:
            raise ValueError("Snapshot not found.")
        return [
            Account(name, category, balance / 100, flow / 100, annual_return, growth)
            for name, category, balance, flow, annual_return, growth in db.execute(
                """SELECT name, category, balance_pence, flow_pence, annual_return,
                          contribution_growth
                   FROM accounts WHERE as_of = ? ORDER BY position""",
                (as_of.isoformat(),),
            )
        ]


def history(path: Path) -> list[dict]:
    with connect(path) as db:
        return [
            {"Date": date.fromisoformat(day), "Net worth": net / 100, "Pensions": pensions / 100}
            for day, net, pensions in db.execute(
                """SELECT s.as_of,
                          SUM(CASE WHEN a.category = 'Debt' THEN -a.balance_pence
                                   ELSE a.balance_pence END),
                          SUM(CASE WHEN a.category = 'Pension' THEN a.balance_pence ELSE 0 END)
                   FROM snapshots s JOIN accounts a ON s.as_of = a.as_of
                   GROUP BY s.as_of ORDER BY s.as_of"""
            )
        ]
