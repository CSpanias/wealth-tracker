# Wealth Tracker

A local Python app for GBP account balances, dated net-worth snapshots, and
editable growth scenarios. Built with Streamlit and SQLite.
Includes a Rich terminal interface matching the cyan headings, tables and coloured
status prefixes used by ad-kit and email-audit.

## Run on Windows

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\wealth-tracker.exe ui
```

Open http://127.0.0.1:8501. The server binds to loopback only. No account or hosting
is needed. Stop it with Ctrl+C.

## Terminal commands

After activating the virtual environment (`.\.venv\Scripts\Activate.ps1`):

```powershell
wealth-tracker --help
wealth-tracker ui
wealth-tracker status
wealth-tracker status --date 2026-10-01
wealth-tracker history
wealth-tracker import C:\path\to\Budgeting.xlsx
wealth-tracker import C:\path\to\Budgeting.xlsx --save
wealth-tracker project --years 20 --inflation 2.5 --spread 2
```

`python -m wealth_tracker` is an alternative to the executable. Import defaults
to a preview and does not create a snapshot. `--save` asks for interactive review
confirmation, defaulting to **no**. `--replace` explicitly allows replacing an
existing date and requires `--save`. Use the browser editor to adjust imported
rates and repayments before relying on projections.

The browser and terminal share the same database. For a separate local data file:
`wealth-tracker --db C:\path\to\other.db status` or
`wealth-tracker --db C:\path\to\other.db ui`.
`WEALTH_TRACKER_DB` can also set the default database location.

## First use

- Open **Accounts & snapshots** and add accounts, or upload your workbook using
  **Import workbook** in the sidebar.
- Enter positive balances, including liabilities under **Debt**. Use only your
  share of a property, its mortgage and its monthly payment.
- Review the snapshot date and **all** imported balances. Set nominal annual
  asset returns after fees, debt APRs, monthly contributions or repayments,
  and annual growth in those monthly flows.
- Confirm review, then save. A complete snapshot is stored for that date.
  Saving the same date requires explicit replacement confirmation.
- Select a saved snapshot to view or copy it. To record a later balance update,
  change the date and balances, then save. All accounts form a complete snapshot;
  missing accounts are not carried forward.
- Use **Preview projections without saving** to try draft account assumptions.
  Adjust years, inflation and the scenario spread in **Projections**. Unsaved
  drafts and scenario controls do not persist across app restarts.

History charts use only recorded snapshots, never imported forecasts. CSV exports
contain financial data; store them securely.

## Workbook import

The initial adapter supports the inspected **Networth Estimate** layout. It checks
the expected labels before reading numeric starting balances from column C.
Current and previous pensions, cash and investment ISAs, property, mortgage and
student loan are separate accounts. Property and mortgage are multiplied by the
ownership share. If the labelled remaining instalment balance is present in B74,
it is also included as a debt.

Only the starting snapshot is proposed. Monthly archives, transaction histories,
other forecast tables, booking details and other free-text debts are not imported.
No formulas are executed. Formula cells need cached numeric results from a
recalculated, saved workbook. Returns and contribution growth deliberately start
at zero because the workbook mixes nominal, real and fee-adjusted assumptions.
Student-loan and instalment repayments also start at zero and require review.
The source workbook is never changed.

## Projection model

Balances project monthly, with month-end contributions or repayments. Asset
returns use the effective monthly equivalent of the entered nominal annual
return. Debt APR is divided by twelve; repayments stop at zero. Monthly flows
increase on each snapshot anniversary.

Lower and higher growth scenarios shift investment, pension and property returns
by the chosen percentage-point spread. They do not change cash or debt rates.
These are deterministic illustrations, not confidence intervals.

Inflation-adjusted values are in snapshot-date purchasing power:
`nominal / (1 + annual inflation) ** elapsed_years`.
Convert a real return to nominal with
`(1 + real_return) * (1 + inflation) - 1`.

All contributions and repayments are assumed to come from income outside the
tracked balances. Do not count transfers between tracked accounts as new
contributions. Once debts are paid off, freed payments are not reinvested.
Pensions and property count toward net worth but are not necessarily accessible.
The non-pension figure still includes property.

Not yet modelled: taxes, contribution limits, income-based student-loan rules or
write-offs, changing mortgage rates, retirement withdrawals, future spending,
goals, detailed budgeting, booking management and investment market volatility.
This is not financial advice.

## Privacy and backups

- Application code is separate from personal data. Workbooks, SQLite databases,
  local exports, secrets and the entire `data` directory are ignored by Git.
- Saved data lives in `data\wealth.db`. Back up this file while the app is stopped.
  Restoring that file restores the recorded snapshots.
- Data is **not encrypted** by this app. Use appropriate device security and
  restrict access to the project folder.
- Workbook uploads are processed in the local server's memory. Streamlit usage
  telemetry is disabled. No bank connections, external APIs, or cloud storage
  are used by application code.
- The app has no authentication and must not be exposed publicly.

## Development

```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check .
```

Tests use synthetic data only. Do not commit financial data or private workbooks.
