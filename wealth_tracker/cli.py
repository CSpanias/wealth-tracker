"""Rich terminal commands using the same accounts and calculations as the browser UI."""

import argparse
import os
import sqlite3
import subprocess
import sys
from datetime import date
from importlib.metadata import version
from pathlib import Path

from rich.console import Console
from rich.prompt import Confirm
from rich.table import Table
from rich.text import Text
from rich_argparse import RawDescriptionRichHelpFormatter

from wealth_tracker.model import Account, project
from wealth_tracker.storage import (
    DEFAULT_DB,
    history,
    list_snapshots,
    load_snapshot,
    save_snapshot,
)
from wealth_tracker.workbook import preview_workbook

console = Console()
error_console = Console(stderr=True)


def section(title: str) -> None:
    console.print(Text(f"\n[{title}]\n", style="bold cyan"))


def message(prefix: str, text: str, style: str, *, error: bool = False) -> None:
    target = error_console if error else console
    target.print(Text.assemble((prefix, style), f" {text}"))


def account_table(accounts: list[Account]) -> Table:
    table = Table()
    table.add_column("Account", style="cyan")
    table.add_column("Category")
    table.add_column("Balance (GBP)", justify="right")
    table.add_column("Monthly flow (GBP)", justify="right")
    table.add_column("Return / APR", justify="right")
    for account in accounts:
        table.add_row(
            Text(account.name),
            account.category,
            f"{account.signed_balance:,.2f}",
            f"{account.monthly_flow:,.2f}",
            f"{account.annual_return:.2%}",
        )
    table.add_section()
    table.add_row(
        Text("Net worth", style="bold"),
        "",
        f"{sum(a.signed_balance for a in accounts):,.2f}",
        "",
        "",
    )
    return table


def iso_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Use a date in YYYY-MM-DD format.") from exc


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(
        prog="wealth-tracker",
        description="Local net-worth tracking and scenario planning (GBP).",
        formatter_class=RawDescriptionRichHelpFormatter,
        epilog=(
            "Examples:\n"
            "  wealth-tracker ui\n"
            "  wealth-tracker status\n"
            "  wealth-tracker import Budgeting.xlsx\n"
            "  wealth-tracker project --years 20 --inflation 2.5\n"
        ),
    )
    root.add_argument(
        "--version", action="version", version=f"%(prog)s {version('wealth-tracker')}"
    )
    root.add_argument("--db", type=Path, default=DEFAULT_DB, help="Local SQLite database path.")
    commands = root.add_subparsers(dest="command", required=True)

    def command(name: str, help_text: str):
        return commands.add_parser(
            name,
            help=help_text,
            description=help_text,
            formatter_class=RawDescriptionRichHelpFormatter,
        )

    ui = command("ui", "Launch the local browser dashboard.")
    ui.add_argument("--port", type=int, default=8501, help="Loopback port (default: 8501).")
    status = command("status", "Show the latest or a selected recorded snapshot.")
    status.add_argument("--date", type=iso_date, help="Snapshot date; defaults to the latest.")
    command("history", "Show dated, recorded net-worth history.")
    importer = command("import", "Preview a workbook; save only with explicit review confirmation.")
    importer.add_argument("workbook", type=Path, help="Path to a compatible .xlsx workbook.")
    importer.add_argument("--date", type=iso_date, help="Override the proposed snapshot date.")
    importer.add_argument(
        "--save", action="store_true", help="Ask for confirmation and save locally."
    )
    importer.add_argument(
        "--replace", action="store_true", help="Allow replacing this date; requires --save."
    )
    projection = command("project", "Show annual lower, central and higher growth illustrations.")
    projection.add_argument("--date", type=iso_date, help="Snapshot date; defaults to the latest.")
    projection.add_argument("--years", type=int, default=30)
    projection.add_argument(
        "--inflation", type=float, default=2.5, help="Annual inflation percent."
    )
    projection.add_argument(
        "--spread",
        type=float,
        default=2,
        help="Scenario growth shift in percentage points (0 to 10).",
    )
    return root


def selected_snapshot(db: Path, selected: date | None) -> tuple[date, list[Account]]:
    if selected is None:
        snapshots = list_snapshots(db)
        if not snapshots:
            raise ValueError(
                "No saved snapshots. Import a workbook or add accounts in the browser UI."
            )
        selected = snapshots[0][0]
    return selected, load_snapshot(db, selected)


def run(args: argparse.Namespace) -> None:
    if args.command == "ui":
        if not 1 <= args.port <= 65535:
            raise ValueError("Port must be between 1 and 65535.")
        entrypoint = Path(__file__).resolve().with_name("ui.py")
        if not entrypoint.is_file():
            raise ValueError(
                "Browser app is missing from this installation. Reinstall wealth-tracker."
            )
        section("WEALTH TRACKER")
        message("[*]", f"Starting local dashboard at http://127.0.0.1:{args.port}", "cyan")
        message("[*]", f"Local database: {args.db.resolve()}", "cyan")
        result = subprocess.call(
            [
                sys.executable,
                "-m",
                "streamlit",
                "run",
                str(entrypoint),
                "--server.address=127.0.0.1",
                f"--server.port={args.port}",
                "--server.headless=true",
                "--server.maxUploadSize=10",
                "--browser.gatherUsageStats=false",
                "--theme.primaryColor=#167D6F",
                "--theme.base=light",
            ],
            cwd=entrypoint.parent,
            env=os.environ | {"WEALTH_TRACKER_DB": str(args.db.resolve())},
        )
        if result:
            raise ValueError(f"Browser server exited with status {result}.")
    elif args.command == "status":
        day, accounts = selected_snapshot(args.db, args.date)
        section(f"SNAPSHOT {day.isoformat()}")
        console.print(account_table(accounts))
        message("[*]", "Debt balances are subtracted. Pension and property are included.", "cyan")
    elif args.command == "history":
        rows = history(args.db)
        if not rows:
            raise ValueError("No recorded history. Save a snapshot first.")
        section("RECORDED HISTORY")
        table = Table()
        table.add_column("Date", style="cyan")
        table.add_column("Net worth (GBP)", justify="right")
        table.add_column("Pensions (GBP)", justify="right")
        for row in rows:
            table.add_row(
                row["Date"].isoformat(), f"{row['Net worth']:,.2f}", f"{row['Pensions']:,.2f}"
            )
        console.print(table)
    elif args.command == "import":
        if args.replace and not args.save:
            raise ValueError("--replace requires --save.")
        preview = preview_workbook(args.workbook.read_bytes())
        day = args.date or preview.as_of
        section(f"IMPORT PREVIEW {day.isoformat()}")
        console.print(account_table(preview.accounts))
        for warning in preview.warnings:
            message("[!]", warning, "yellow")
        if not args.save:
            message("[*]", "Preview only; nothing saved. Use --save to review and confirm.", "cyan")
            return
        if not Confirm.ask(
            "Have you reviewed the date, balances, zero rates and liabilities? Save this snapshot?",
            default=False,
            console=console,
        ):
            message("[!]", "Import cancelled; nothing saved.", "yellow")
            return
        save_snapshot(
            args.db, day, preview.accounts, "Reviewed workbook import", replace=args.replace
        )
        message(
            "[+]",
            "Snapshot saved locally. Set rates and repayments in the browser editor.",
            "green",
        )
    elif args.command == "project":
        if not 0 <= args.spread <= 10:
            raise ValueError("Scenario spread must be between 0 and 10 percentage points.")
        day, accounts = selected_snapshot(args.db, args.date)
        paths = {
            name: project(accounts, day, args.years, args.inflation / 100, shift / 100)
            for name, shift in [("Lower", -args.spread), ("Central", 0), ("Higher", args.spread)]
        }
        section(f"PROJECTIONS FROM {day.isoformat()}")
        table = Table(title="GBP; nominal except the central real column")
        for name in ("Date", "Lower", "Central", "Higher", "Central (real)"):
            table.add_column(name, style="cyan" if name == "Date" else None, justify="right")
        for month in range(0, args.years * 12 + 1, 12):
            table.add_row(
                paths["Central"][month].date.isoformat(),
                *(
                    f"{paths[name][month].net_worth:,.0f}"
                    for name in ("Lower", "Central", "Higher")
                ),
                f"{paths['Central'][month].real_net_worth:,.0f}",
            )
        console.print(table)
        message(
            "[*]",
            f"Inflation: {args.inflation:g}%. Growth spread: +/-{args.spread:g} points. "
            "Real values use snapshot-date purchasing power.",
            "cyan",
        )
        message(
            "[!]",
            "Illustrations, not financial advice or probability ranges. Pension and property "
            "are included. Flows are funded externally; no spending or drawdown. Taxes, limits, "
            "loan write-offs and rate changes are excluded. "
            "Paid-off debt payments are not reinvested.",
            "yellow",
        )


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        run(args)
    except (ValueError, OSError, sqlite3.Error) as exc:
        message("[-]", str(exc), "red", error=True)
        return 1
    except (KeyboardInterrupt, EOFError):
        message("[!]", "Interrupted.", "yellow", error=True)
        return 130
    return 0
