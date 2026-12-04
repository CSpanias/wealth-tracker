"""Small Rich launcher for the local browser dashboard."""

import argparse
import os
import sqlite3
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

from rich.console import Console
from rich.table import Table
from rich.text import Text
from rich_argparse import RawDescriptionRichHelpFormatter

from wealth_tracker.budget import calculate_budget, list_budget_months, load_budget
from wealth_tracker.storage import DEFAULT_DB, list_snapshots, load_snapshot

console = Console()
error_console = Console(stderr=True)


def message(prefix: str, text: str, style: str, *, error: bool = False) -> None:
    target = error_console if error else console
    target.print(Text.assemble((prefix, style), f" {text}"))


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(
        prog="wealth-tracker",
        usage="%(prog)s [options]",
        description="Open the local household budget and wealth dashboard.",
        formatter_class=RawDescriptionRichHelpFormatter,
    )
    root.add_argument("command", nargs="?", choices=("ui",), default="ui", help=argparse.SUPPRESS)
    root.add_argument(
        "--version", action="version", version=f"%(prog)s {version('wealth-tracker')}"
    )
    root.add_argument("--port", type=int, default=8501, help="Local port (default: 8501).")
    root.add_argument(
        "--db", type=Path, default=DEFAULT_DB, help="Override the local database path."
    )
    root.add_argument(
        "--summary",
        action="store_true",
        help="Print saved joint transfers and net worth, then exit.",
    )
    return root


def show_summary(path: Path) -> None:
    if not path.exists():
        message(
            "[*]",
            "No saved data yet. Run wealth-tracker to set up your budget and accounts.",
            "cyan",
        )
        return
    months = list_budget_months(path)
    if months:
        budget = load_budget(path, months[0])
        summary = calculate_budget(budget)
        console.print(Text(f"\n[HOUSEHOLD BUDGET {budget.month:%Y-%m}]\n", style="bold cyan"))
        table = Table()
        table.add_column("Person", style="cyan")
        table.add_column("Joint transfer (GBP)", justify="right")
        table.add_column("Planned remainder (GBP)", justify="right")
        table.add_row(
            "You",
            f"{summary.your_joint_pence / 100:,.2f}",
            f"{summary.your_remaining_pence / 100:,.2f}",
        )
        table.add_row(
            "Partner",
            f"{summary.partner_joint_pence / 100:,.2f}",
            f"{summary.partner_remaining_pence / 100:,.2f}",
        )
        console.print(table)
        if summary.your_remaining_pence < 0 or summary.partner_remaining_pence < 0:
            message("[!]", "The plan exceeds at least one person's take-home income.", "yellow")
    else:
        message("[*]", "No saved household budget yet.", "cyan")
    snapshots = list_snapshots(path)
    if snapshots:
        day = snapshots[0][0]
        net = sum(account.signed_balance for account in load_snapshot(path, day))
        message("[*]", f"Net worth on {day.isoformat()}: GBP {net:,.2f}", "cyan")
        message(
            "[*]", "Includes pensions and property; uses saved balances, not projections.", "cyan"
        )
    else:
        message("[*]", "No saved net-worth snapshot yet.", "cyan")


def run(args: argparse.Namespace) -> None:
    if args.summary:
        show_summary(args.db)
        return
    if not 1 <= args.port <= 65535:
        raise ValueError("Port must be between 1 and 65535.")
    entrypoint = Path(__file__).resolve().with_name("ui.py")
    if not entrypoint.is_file():
        raise ValueError("Browser app is missing from this installation. Reinstall wealth-tracker.")
    console.print(Text("\n[WEALTH TRACKER]\n", style="bold cyan"))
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
