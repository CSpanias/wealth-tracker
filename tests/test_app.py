from datetime import date
from pathlib import Path

import pytest
from streamlit.dataframe_util import convert_arrow_bytes_to_pandas_df
from streamlit.testing.v1 import AppTest

from wealth_tracker import storage
from wealth_tracker.model import Account

APP = Path(__file__).resolve().parents[1] / "wealth_tracker" / "ui.py"


def test_empty_app_loads_and_requires_accounts(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DEFAULT_DB", tmp_path / "empty.db")
    app = AppTest.from_file(str(APP)).run()
    assert not app.exception
    assert not app.error
    app.button[0].click().run()
    assert not app.exception
    assert any("at least one account" in e.value for e in app.error)


def test_saved_accounts_render_project_and_require_review_before_save(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    monkeypatch.setattr(storage, "DEFAULT_DB", db)
    storage.save_snapshot(
        db,
        date(2025, 1, 1),
        [Account("Savings", "Cash", 10000, 100, 0.03), Account("Loan", "Debt", 1000, 100, 0.06)],
    )
    app = AppTest.from_file(str(APP)).run(timeout=20)
    assert not app.exception
    assert not app.error
    assert app.metric[0].value == "£9,000.00"
    app.slider[0].set_value(10).run()
    assert not app.exception
    assert "Central ending net worth" in app.metric[3].label
    app.button[0].click().run()
    assert any("Review and confirm" in e.value for e in app.error)
    app.checkbox[1].check()
    app.button[0].click().run()
    assert any("already exists" in e.value for e in app.error)
    app.checkbox[0].check()
    app.text_input[0].set_value("Reviewed update")
    app.button[0].click().run()
    assert not app.exception
    assert not app.error
    assert storage.list_snapshots(db)[0][1] == "Reviewed update"


@pytest.mark.parametrize(
    ("category", "expected", "balance"),
    [("Cash", "267,718.87", 267718.87), ("Debt", "-267,718.87", -267718.87)],
)
def test_projection_table_groups_thousands_without_changing_numeric_values(
    tmp_path, monkeypatch, category, expected, balance
):
    db = tmp_path / "test.db"
    monkeypatch.setattr(storage, "DEFAULT_DB", db)
    storage.save_snapshot(db, date(2025, 1, 1), [Account("Test", category, abs(balance))])
    app = AppTest.from_file(str(APP)).run(timeout=20)
    assert not app.exception
    table = app.dataframe[-1]
    displayed = convert_arrow_bytes_to_pandas_df(table.proto.arrow_data.styler.display_values)
    assert list(displayed.iloc[0, 1:]) == [expected, expected, "0.00", expected]
    assert table.value["Nominal net worth"].iloc[0] == balance
