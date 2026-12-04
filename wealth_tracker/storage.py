"""SQLite persistence for complete, dated snapshots. Money is stored in pence."""

import os
import sqlite3
from contextlib import contextmanager
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from platformdirs import user_data_path

from wealth_tracker.model import Account, validate_accounts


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
