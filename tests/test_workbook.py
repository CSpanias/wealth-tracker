from datetime import date
from io import BytesIO

import pytest
from openpyxl import Workbook

from wealth_tracker.workbook import preview_workbook


@pytest.fixture
def workbook():
    book = Workbook()
    sheet = book.active
    sheet.title = "Networth Estimate"
    values = {
        "B3": "Starting date",
        "C3": date(2025, 1, 1),
        "B5": "Current pension pot",
        "C5": 1000,
        "B6": "Previous L&G pension",
        "C6": 2000,
        "B7": "Monthly total pension contribution",
        "C7": 100,
        "B10": "Stocks & Shares ISA balance",
        "C10": 3000,
        "B11": "Monthly ISA contribution",
        "C11": 200,
        "B13": "Cash ISA balance",
        "C13": 4000,
        "B15": "House market value",
        "C15": 200000,
        "B16": "Outstanding mortgage",
        "C16": 150000,
        "B17": "Your ownership share",
        "C17": 0.5,
        "B19": "Monthly mortgage payment",
        "C19": 1000,
        "B25": "Student loan balance",
        "C25": 5000,
        "A74": "Remaining interest-free Rack payments",
        "B74": "\u2212\u00a31,200",
    }
    for cell, value in values.items():
        sheet[cell] = value
    return book


def content(workbook):
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def test_import_maps_starting_accounts_and_ownership_not_forecast_totals(workbook):
    workbook.active["C96"] = 999999999
    preview = preview_workbook(content(workbook))
    accounts = {a.name: a for a in preview.accounts}
    assert preview.as_of == date(2025, 1, 1)
    assert len(accounts) == 8
    assert accounts["Home (your share)"].balance == 100000
    assert accounts["Mortgage (your share)"].balance == 75000
    assert accounts["Mortgage (your share)"].monthly_flow == 500
    assert accounts["Current pension"].monthly_flow == 100
    assert accounts["Student loan"].monthly_flow == 0
    assert accounts["Remaining instalments"].balance == 1200
    assert sum(a.signed_balance for a in preview.accounts) == 28800
    assert all(a.annual_return == 0 for a in preview.accounts)
    assert any("0%" in warning for warning in preview.warnings)


@pytest.mark.parametrize(
    ("cell", "value", "message"),
    [
        ("B15", "Moved label", "layout changed"),
        ("C17", 1.5, "ownership share"),
        ("C17", 0, "ownership share"),
        ("C5", "=SUM(1,2)", "cached formula"),
        ("C13", -10, "non-negative"),
        ("C3", "next year", "Excel date"),
        ("B74", "unknown", "unrecognised"),
    ],
)
def test_invalid_or_uncalculated_workbook_is_rejected(workbook, cell, value, message):
    workbook.active[cell] = value
    with pytest.raises(ValueError, match=message):
        preview_workbook(content(workbook))


def test_missing_other_debt_is_explicitly_reported(workbook):
    workbook.active["A74"] = None
    preview = preview_workbook(content(workbook))
    assert len(preview.accounts) == 7
    assert any("Other debts were not imported" in warning for warning in preview.warnings)


def test_short_worksheet_without_optional_debt_rows_is_supported(workbook):
    workbook.active.delete_rows(26, 49)
    preview = preview_workbook(content(workbook))
    assert len(preview.accounts) == 7
    assert any("Other debts were not imported" in warning for warning in preview.warnings)


def test_invalid_file_and_missing_sheet_are_actionable(workbook):
    with pytest.raises(ValueError, match="valid .xlsx"):
        preview_workbook(b"not an excel workbook")
    workbook.active.title = "Unexpected"
    with pytest.raises(ValueError, match="Expected a 'Networth Estimate'"):
        preview_workbook(content(workbook))
