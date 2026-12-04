"""Read a reviewed starting snapshot, never spreadsheet forecasts or transactions."""

import math
import re
from dataclasses import dataclass
from datetime import date, datetime
from io import BytesIO
from zipfile import BadZipFile

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from wealth_tracker.model import Account


@dataclass(frozen=True)
class ImportPreview:
    as_of: date
    accounts: list[Account]
    warnings: tuple[str, ...]


def preview_workbook(content: bytes) -> ImportPreview:
    try:
        workbook = load_workbook(BytesIO(content), data_only=True, read_only=True, keep_links=False)
    except (BadZipFile, InvalidFileException, OSError, KeyError) as exc:
        raise ValueError("Cannot read this workbook. Upload a valid .xlsx file.") from exc
    try:
        if "Networth Estimate" not in workbook.sheetnames:
            raise ValueError("Expected a 'Networth Estimate' sheet. No data has been imported.")
        sheet = workbook["Networth Estimate"]
        rows = list(sheet.iter_rows(min_row=1, max_row=74, max_col=4, values_only=True))

        def value(cell: str):
            column = ord(cell[0]) - ord("A")
            row = int(cell[1:]) - 1
            return rows[row][column] if row < len(rows) else None

        expected = {
            "B3": "Starting date",
            "B5": "Current pension pot",
            "B6": "Previous L&G pension",
            "B7": "Monthly total pension contribution",
            "B10": "Stocks & Shares ISA balance",
            "B11": "Monthly ISA contribution",
            "B13": "Cash ISA balance",
            "B15": "House market value",
            "B16": "Outstanding mortgage",
            "B17": "Your ownership share",
            "B19": "Monthly mortgage payment",
            "B25": "Student loan balance",
        }
        for cell, label in expected.items():
            if value(cell) != label:
                raise ValueError(f"Workbook layout changed at {cell}; expected '{label}'.")

        def number(cell: str) -> float:
            result = value(cell)
            if isinstance(result, bool) or not isinstance(result, (int, float)):
                raise ValueError(
                    f"{cell} must contain a number or a cached formula result. "
                    "Recalculate and save the workbook in Excel first."
                )
            if not math.isfinite(result) or result < 0:
                raise ValueError(f"{cell} must contain a finite, non-negative number.")
            return float(result)

        day = value("C3")
        if isinstance(day, datetime):
            day = day.date()
        if not isinstance(day, date):
            raise ValueError("C3 must be an Excel date. Review the workbook's starting date.")
        share = number("C17")
        if not 0 < share <= 1:
            raise ValueError("Property ownership share must be greater than zero and at most 100%.")
        accounts = [
            Account("Current pension", "Pension", number("C5"), number("C7")),
            Account("Previous pension", "Pension", number("C6")),
            Account("Stocks & Shares ISA", "Investment", number("C10"), number("C11")),
            Account("Cash ISA", "Cash", number("C13")),
            Account("Home (your share)", "Property", number("C15") * share),
            Account("Mortgage (your share)", "Debt", number("C16") * share, number("C19") * share),
            Account("Student loan", "Debt", number("C25")),
        ]
        warnings = [
            "These are starting assumptions, not verified historical balances. "
            "Confirm the snapshot date and every amount before saving.",
            "All annual rates and contribution growth start at 0%. The workbook mixes real, "
            "nominal and fee-adjusted assumptions. Set nominal returns AFTER fees and debt APRs "
            "in the editor before using the projections.",
            "Property, mortgage and mortgage payments use your ownership share. "
            "Confirm that your share of the payment matches this allocation.",
            "Student-loan repayments start at zero. Enter a monthly repayment; "
            "income-based thresholds and write-off rules are not modelled.",
        ]
        if value("A74") == "Remaining interest-free Rack payments":
            raw = value("B74")
            if isinstance(raw, (int, float)) and not isinstance(raw, bool) and math.isfinite(raw):
                remaining = abs(float(raw))
            elif isinstance(raw, str) and re.fullmatch(r"[−\-]?\s*£?\s*[\d,]+(?:\.\d{1,2})?", raw):
                remaining = float(re.sub(r"[^\d.]", "", raw))
            else:
                raise ValueError("B74 contains an unrecognised remaining instalment balance.")
            accounts.append(Account("Remaining instalments", "Debt", remaining))
            warnings.append(
                "Remaining instalments were included from B74. Set their monthly repayment. "
                "Other free-text debts are not automatically parsed."
            )
        else:
            warnings.append(
                "Other debts were not imported. Add any remaining instalments or other liabilities."
            )
        return ImportPreview(day, accounts, tuple(warnings))
    finally:
        workbook.close()
