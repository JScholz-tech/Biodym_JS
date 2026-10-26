"""KPI tables: the opening stock is the defined initial stock, and the dashboard formatting."""
from __future__ import annotations

import contextlib
import io

import pandas as pd
import pytest
from reporting.kpi_dashboard import _format_value, calculate_stock_analysis, kpi_table_style

import plot_harness


@pytest.fixture(scope="module")
def t07():
    with contextlib.redirect_stdout(io.StringIO()):
        return plot_harness.solve("T07_Initial_Stock")["mfa"]


def test_initial_stock_is_the_opening_stock_not_the_first_year_end(t07):
    df = calculate_stock_analysis(t07)
    mat = df[df["Element"] == "material"].set_index("Process_ID")
    # P1 and P3 start with 1000 Mg (T07 config); P2/P4 start empty and only fill.
    assert mat.loc[1, "Initial_Stock"] == pytest.approx(1000.0)
    assert mat.loc[3, "Initial_Stock"] == pytest.approx(1000.0)
    assert mat.loc[2, "Initial_Stock"] == pytest.approx(0.0, abs=1e-9)
    # The old value (stock at the end of the first year) stays available.
    assert mat.loc[2, "First_Year_End_Stock"] > 0
    assert mat.loc[1, "First_Year_End_Stock"] < 1000.0


@pytest.mark.parametrize("value, decimals, shown", [
    (0, "auto", "0"),
    (3.2e-13, "auto", "3.20e-13"),
    (0.2425, "auto", "0.242"),
    (4685437.2155143, "auto", "4,685,437.22"),
    (4685437.2155143, 0, "4,685,437"),
    (-12.5, 1, "-12.5"),
    (2.78e-62, "auto", "0"),
    (2.78e-62, 3, "0"),
])
def test_value_format(value, decimals, shown):
    assert _format_value(value, decimals) == shown


def test_table_style_scales_masses_not_years_or_shares():
    df = pd.DataFrame({"Year": [2025], "Element": ["TC"], "Total Input": [280.0],
                       "Critical Deviation (%)": [50.0], "Peak_Year": [2030]})
    html = kpi_table_style(df, scale=1e-3, unit="Gg", caption="Annual KPIs").to_html()
    assert "0.280" in html                 # 280 Mg shown as 0.280 Gg
    assert "50.00" in html                 # a share is not scaled
    assert "2025" in html and "2030" in html and "2,025" not in html
    assert "Constituent" in html and "Annual KPIs [Gg]" in html
