# -*- coding: utf-8 -*-
"""Initial Stock tab: one editor for DSM and FOMP initial stocks."""
from systemdefiner import storage
from systemdefiner.models.config_schema import (
    CaseStudyConfig,
    FompParams,
    InitialStockEntry,
    ModelSettings,
    Process,
    ProcessLogic,
    StockConfig,
)


def _study(name, logic, stock, **proc):
    cfg = CaseStudyConfig(
        name=name,
        model=ModelSettings(start_year=2025, end_year=2030,
                            elements=["material", "WC", "DM", "TC"]),
        processes=[
            Process(id=0, name="Env", logic=ProcessLogic.input),
            Process(id=1, name="Pool", logic=logic, stock=stock, **proc),
        ],
        initial_stocks=[InitialStockEntry(
            process_id=1, material_quantity=1000.0,
            composition={"material": 1.0, "DM": 1.0, "TC": 0.45}, labile_share=0.1)],
    )
    storage.save_case_study(cfg)


def test_fomp_tab_shows_labile_share_without_steady_state_helper(client):
    _study("fomp_is", ProcessLogic.fomp, StockConfig.initial_stock_decay,
           fomp=FompParams(f_labile=0.8, k_labile=15.0, k_recalcitrant=0.05))
    r = client.get("/fomp_is/initial_stock/1")
    assert r.status_code == 200
    assert 'name="is_labile_share"' in r.text
    assert "fillEquilibrium" not in r.text  # removed: an initial stock is always an own assumption
    assert "end of the year before the first simulation year" in r.text
    assert "Decay constant" not in r.text


def test_save_keeps_labile_share(client):
    _study("fomp_save", ProcessLogic.fomp, StockConfig.initial_stock_decay,
           fomp=FompParams())
    r = client.post("/fomp_save/initial_stock/1", data={
        "is_material_quantity": "500", "is_DM": "1.0", "is_TC": "0.45",
        "is_labile_share": "0.25"}, follow_redirects=False)
    assert r.status_code == 303
    entry = storage.load_case_study("fomp_save").initial_stocks[0]
    assert entry.labile_share == 0.25 and entry.material_quantity == 500.0


def test_cohort_tab_offers_engine_distributions_only(client):
    _study("dsm_is", ProcessLogic.dsm, StockConfig.initial_stock_cohort)
    r = client.get("/dsm_is/initial_stock/1")
    assert r.status_code == 200
    assert ">Exponential<" in r.text and ">Weibull<" not in r.text
    assert 'name="is_labile_share"' not in r.text
