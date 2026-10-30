# -*- coding: utf-8 -*-
"""Mutation-route consistency tests.

Each test replays a mutation sequence from the 2026-07 SystemDefiner audit and
asserts (a) the specific references were cascaded/purged and (b)
``check_config_consistency`` reports no errors afterwards.
"""
from __future__ import annotations

import pytest

from systemdefiner import storage
from systemdefiner.cascades import (
    _compact_process_ids,
    _purge_flow_references,
    _remap_embedded_ids,
    _rename_flow_id,
)
from systemdefiner.consistency import check_config_consistency
from systemdefiner.models.config_schema import (
    CaseStudyConfig,
    DsmComponentItem,
    DynamicTCPoint,
    DsmParams,
    Flow,
    FlowCapParams,
    FlowComposition,
    FlowDataEntry,
    FompParams,
    InitialStockEntry,
    McParameter,
    Process,
    ProcessLogic,
    ScenarioDefinition,
    ScenarioModification,
    StockConfig,
    TCConfig,
    TransferCoefficient,
)


def _errors(cfg) -> list[str]:
    return [i["message"] for i in check_config_consistency(cfg) if i["level"] == "error"]


def _scenario_names(cfg) -> list[str]:
    return [m.parameter_name for s in cfg.scenarios for m in s.modifications]


def _mc_names(cfg) -> list[str]:
    return [m.parameter_id for m in cfg.mc_parameters]


# ══════════════════════════════════════════════════════════════════════════════
# Renumber (Findings 1, 7, 11b)
# ══════════════════════════════════════════════════════════════════════════════


def _gapped_study(name="renumber_test") -> CaseStudyConfig:
    """P0 Input, P1 Splitter, P3 FOMP, P4 Output — gap at ID 2."""
    cfg = CaseStudyConfig(
        name=name,
        processes=[
            Process(id=0, name="Source", logic=ProcessLogic.input),
            Process(
                id=1, name="Sorter", logic=ProcessLogic.splitter, tc_config=TCConfig.dynamic
            ),
            Process(
                id=3,
                name="Soil",
                logic=ProcessLogic.fomp,
                stock=StockConfig.stock,
                fomp=FompParams(outflow_id="F_03_04"),
            ),
            Process(id=4, name="Sink", logic=ProcessLogic.output),
        ],
        flows=[
            Flow(id="F_00_01", name="in", from_process=0, to_process=1),
            Flow(id="F_01_03", name="a", from_process=1, to_process=3),
            Flow(id="F_01_03_2", name="b", from_process=1, to_process=3),
            Flow(id="F_03_04", name="out", from_process=3, to_process=4),
        ],
        transfer_coefficients=[
            # Dynamic, so the scenario's year window on it is honoured (R8).
            TransferCoefficient(
                process_id=1, flow_id="F_01_03", tc_type="dynamic",
                time_series=[DynamicTCPoint(year=2025, values={"material": 1.0})],
            ),
        ],
        flow_data=[FlowDataEntry(flow_id="F_00_01", values={2025: 100.0})],
        flow_compositions=[
            FlowComposition(flow_id="F_00_01", values={"material": 1.0})
        ],
        # The scenario and the MC rows deliberately target the same parameters
        # (that is what makes this a renumber test) but over DISJOINT year
        # windows. Overlapping them would be a real misconfiguration: MC draws
        # are applied on top of scenario changes, and the default MC operation
        # 'set' would silently discard the scenario modification — which the
        # consistency checker reports as an error, unrelated to renumbering.
        scenarios=[
            ScenarioDefinition(
                name="S1",
                modifications=[
                    ScenarioModification(
                        parameter_name="F_01_03", operation="multiply", new_value=1.1,
                        start_year=2025, end_year=2030,
                    ),
                    ScenarioModification(
                        parameter_name="TC_E1_01_03", operation="replace", new_value=0.5,
                        start_year=2025, end_year=2030,
                    ),
                    # No year window: a FOMP constant is one value per run (R8).
                    ScenarioModification(
                        parameter_name="P03_decay_k1 (Labile pool)", operation="replace",
                        new_value=2.0,
                    ),
                ],
            )
        ],
        mc_parameters=[
            McParameter(
                parameter_id="TC_E1_01_03", distribution="normal", mean=1.0, std=0.1,
                start_year=2031,
            ),
            # No year window: FOMP constants are time-invariant, and the engine
            # rejects a windowed row. 'multiply' composes with the scenario's
            # value instead of overwriting it (R7).
            McParameter(
                parameter_id="P03_decay_k1 (Labile pool)", distribution="normal",
                mean=1.0, std=0.1, operation="multiply",
            ),
        ],
    )
    return cfg


class TestRenumber:
    def test_renumber_remaps_scenario_and_mc_names(self, client):
        storage.save_case_study(_gapped_study())
        client.post("/renumber_test/processes/renumber")
        cfg = storage.load_case_study("renumber_test")
        assert _scenario_names(cfg) == [
            "F_01_02",
            "TC_E1_01_02",
            "P02_decay_k1 (Labile pool)",
        ]
        assert _mc_names(cfg) == ["TC_E1_01_02", "P02_decay_k1 (Labile pool)"]
        # The scenario row sits on a Splitter outflow so its name is remapped;
        # R9 rightly flags that the change has no effect, which is not checked here.
        assert [e for e in _errors(cfg) if "recomputes" not in e] == []

    def test_renumber_renames_suffixed_duplicate_edges(self, client):
        storage.save_case_study(_gapped_study())
        client.post("/renumber_test/processes/renumber")
        cfg = storage.load_case_study("renumber_test")
        flow_ids = {f.id for f in cfg.flows}
        assert flow_ids == {"F_00_01", "F_01_02", "F_01_02_2", "F_02_03"}
        # the duplicate edge kept its suffix and follows the new endpoints
        f2 = next(f for f in cfg.flows if f.id == "F_01_02_2")
        assert (f2.from_process, f2.to_process) == (1, 2)

    def test_renumber_updates_fomp_outflow_pointer(self, client):
        storage.save_case_study(_gapped_study())
        client.post("/renumber_test/processes/renumber")
        cfg = storage.load_case_study("renumber_test")
        soil = next(p for p in cfg.processes if p.name == "Soil")
        assert soil.id == 2
        assert soil.fomp.outflow_id == "F_02_03"

    def test_renumber_remaps_flowcap_cap_tc_id(self, client):
        cfg = CaseStudyConfig(
            name="cap_renumber",
            processes=[
                Process(id=0, name="Source", logic=ProcessLogic.input),
                Process(
                    id=3,
                    name="Cap",
                    logic=ProcessLogic.flowcap,
                    flowcap=FlowCapParams(
                        capped_flow_id="F_03_04",
                        cap_series={2025: 10.0},
                        cap_tc_id="TC_Cap_03",
                    ),
                ),
                Process(id=4, name="Sink", logic=ProcessLogic.output),
            ],
            flows=[
                Flow(id="F_00_03", name="in", from_process=0, to_process=3),
                Flow(id="F_03_04", name="capped", from_process=3, to_process=4),
            ],
            scenarios=[
                ScenarioDefinition(
                    name="S1",
                    modifications=[
                        ScenarioModification(parameter_name="TC_Cap_03", new_value=20.0)
                    ],
                )
            ],
        )
        storage.save_case_study(cfg)
        client.post("/cap_renumber/processes/renumber")
        cfg = storage.load_case_study("cap_renumber")
        cap = next(p for p in cfg.processes if p.name == "Cap")
        assert cap.id == 1
        assert cap.flowcap.cap_tc_id == "TC_Cap_01"
        assert _scenario_names(cfg) == ["TC_Cap_01"]
        assert _errors(cfg) == []

    def test_remap_leaves_dangling_and_custom_names_alone(self):
        id_map = {0: 0, 1: 1, 3: 2}
        assert _remap_embedded_ids("P09_decay_k1 (Labile pool)", id_map) == (
            "P09_decay_k1 (Labile pool)"
        )
        assert _remap_embedded_ids("My_Custom_Param", id_map) == "My_Custom_Param"
        assert _remap_embedded_ids("TC_E1_03_09", id_map) == "TC_E1_03_09"


# ══════════════════════════════════════════════════════════════════════════════
# Process delete + ID reuse (Finding 2)
# ══════════════════════════════════════════════════════════════════════════════


class TestDeleteProcess:
    def _study(self, name="delete_test") -> CaseStudyConfig:
        return CaseStudyConfig(
            name=name,
            processes=[
                Process(id=0, name="Source", logic=ProcessLogic.input),
                Process(id=1, name="Sorter", logic=ProcessLogic.splitter),
                Process(
                    id=2,
                    name="Soil",
                    logic=ProcessLogic.fomp,
                    stock=StockConfig.stock,
                    fomp=FompParams(outflow_id="F_02_03"),
                ),
                Process(id=3, name="Sink", logic=ProcessLogic.output),
            ],
            flows=[
                Flow(id="F_00_01", name="in", from_process=0, to_process=1),
                Flow(id="F_01_02", name="mid", from_process=1, to_process=2),
                Flow(id="F_02_03", name="out", from_process=2, to_process=3),
            ],
            scenarios=[
                ScenarioDefinition(
                    name="S1",
                    modifications=[
                        ScenarioModification(
                            parameter_name="P02_decay_k1 (Labile pool)", new_value=2.0
                        ),
                        ScenarioModification(parameter_name="TC_E1_01_02", new_value=0.5),
                        ScenarioModification(parameter_name="F_00_01", new_value=1.1),
                    ],
                )
            ],
            mc_parameters=[
                McParameter(
                    parameter_id="P02_decay_k1 (Labile pool)",
                    distribution="normal",
                    mean=1.0,
                    std=0.1,
                ),
            ],
        )

    def test_delete_purges_embedded_param_names(self, client):
        storage.save_case_study(self._study())
        client.post("/delete_test/processes/2/delete")
        cfg = storage.load_case_study("delete_test")
        # P02_… (embedded pid) and TC_E1_01_02 (pair touches P2) are gone;
        # the unrelated flow modification survives.
        assert _scenario_names(cfg) == ["F_00_01"]
        assert _mc_names(cfg) == []
        assert _errors(cfg) == []

    def test_reused_id_does_not_inherit_stale_params(self, client):
        storage.save_case_study(self._study())
        client.post("/delete_test/processes/2/delete")
        # process_new fills the gap → new process gets ID 2
        client.post(
            "/delete_test/processes/new",
            data={"name": "NewProc", "logic": "Splitter", "stock": "No_Stock"},
        )
        cfg = storage.load_case_study("delete_test")
        new = next(p for p in cfg.processes if p.name == "NewProc")
        assert new.id == 2
        # nothing referencing P2 remains from the deleted FOMP process
        assert all("P02" not in n for n in _scenario_names(cfg) + _mc_names(cfg))
        assert _errors(cfg) == []


# ══════════════════════════════════════════════════════════════════════════════
# DSM_Component spare-part flow pointers (Finding 3)
# ══════════════════════════════════════════════════════════════════════════════


def _dsm_component_study(name="sparepart_test") -> CaseStudyConfig:
    return CaseStudyConfig(
        name=name,
        model={"elements": ["material", "electronics", "housing"]},
        processes=[
            Process(id=0, name="Source", logic=ProcessLogic.input),
            Process(
                id=1,
                name="Printers",
                logic=ProcessLogic.dsm_component,
                stock=StockConfig.stock,
                dsm=DsmParams(
                    components=[
                        DsmComponentItem(
                            element="electronics",
                            mean_lifetime=5.0,
                            sparepart_outflow="F_01_02",
                            sparepart_inflow="F_00_01",
                        )
                    ]
                ),
            ),
            Process(id=2, name="WEEE", logic=ProcessLogic.output),
        ],
        flows=[
            Flow(id="F_00_01", name="parts in", from_process=0, to_process=1),
            Flow(id="F_01_02", name="worn parts", from_process=1, to_process=2),
        ],
    )


class TestSparepartPointers:
    def test_rename_cascades_to_sparepart_fields(self):
        cfg = _dsm_component_study()
        _rename_flow_id(cfg, "F_01_02", "F_01_09")
        comp = cfg.processes[1].dsm.components[0]
        assert comp.sparepart_outflow == "F_01_09"

    def test_purge_blanks_sparepart_fields(self):
        cfg = _dsm_component_study()
        _purge_flow_references(cfg, {"F_00_01"})
        comp = cfg.processes[1].dsm.components[0]
        assert comp.sparepart_inflow == ""
        assert comp.sparepart_outflow == "F_01_02"  # untouched

    def test_renumber_cascades_to_sparepart_fields(self):
        cfg = _dsm_component_study()
        # introduce a gap: shift everything up by deleting nothing but renaming ids
        for p in cfg.processes:
            if p.id >= 1:
                p.id += 1  # ids: 0, 2, 3
        for f in cfg.flows:
            if f.from_process >= 1:
                f.from_process += 1
            if f.to_process >= 1:
                f.to_process += 1
        cfg.flows[0].id = "F_00_02"
        cfg.flows[1].id = "F_02_03"
        comp = cfg.processes[1].dsm.components[0]
        comp.sparepart_inflow = "F_00_02"
        comp.sparepart_outflow = "F_02_03"
        _compact_process_ids(cfg)
        assert comp.sparepart_inflow == "F_00_01"
        assert comp.sparepart_outflow == "F_01_02"

    def test_flow_delete_route_blanks_sparepart(self, client):
        storage.save_case_study(_dsm_component_study())
        client.post("/sparepart_test/flows/F_01_02/delete")
        cfg = storage.load_case_study("sparepart_test")
        comp = cfg.processes[1].dsm.components[0]
        assert comp.sparepart_outflow == ""

    def test_flow_rewire_route_follows_sparepart(self, client):
        cfg = _dsm_component_study()
        cfg.processes.append(Process(id=3, name="Recycler", logic=ProcessLogic.output))
        storage.save_case_study(cfg)
        # rewire worn-parts flow to the recycler → ID auto-syncs to F_01_03
        client.post(
            "/sparepart_test/flows/F_01_02/edit",
            data={"name": "worn parts", "from_process": 1, "to_process": 3},
        )
        cfg = storage.load_case_study("sparepart_test")
        comp = cfg.processes[1].dsm.components[0]
        assert comp.sparepart_outflow == "F_01_03"


# ══════════════════════════════════════════════════════════════════════════════
# Flow rewire: TC ownership + stranded data (Findings 5, 9)
# ══════════════════════════════════════════════════════════════════════════════


def _rewire_study(name="rewire_test") -> CaseStudyConfig:
    """P0 Input → P1 Splitter → {P2, P3 Splitter} → P4 Output."""
    return CaseStudyConfig(
        name=name,
        processes=[
            Process(id=0, name="Source", logic=ProcessLogic.input),
            Process(
                id=1, name="SorterA", logic=ProcessLogic.splitter, tc_config=TCConfig.static
            ),
            Process(id=2, name="Mid", logic=ProcessLogic.pass_through),
            Process(
                id=3, name="SorterB", logic=ProcessLogic.splitter, tc_config=TCConfig.static
            ),
            Process(id=4, name="Sink", logic=ProcessLogic.output),
        ],
        flows=[
            Flow(id="F_00_01", name="in", from_process=0, to_process=1),
            Flow(id="F_01_04", name="direct", from_process=1, to_process=4),
            Flow(id="F_03_04", name="b-out", from_process=3, to_process=4),
        ],
        transfer_coefficients=[
            TransferCoefficient(
                process_id=1, flow_id="F_01_04", tc_type="static", values={"material": 1.0}
            ),
        ],
        flow_data=[FlowDataEntry(flow_id="F_00_01", values={2025: 100.0})],
        flow_compositions=[FlowComposition(flow_id="F_00_01", values={"material": 1.0})],
    )


class TestFlowRewire:
    def test_tc_ownership_moves_with_source(self, client):
        storage.save_case_study(_rewire_study())
        # rewire F_01_04 from SorterA (P1) to SorterB (P3) → ID syncs F_03_04_2
        client.post(
            "/rewire_test/flows/F_01_04/edit",
            data={"name": "direct", "from_process": 3, "to_process": 4},
        )
        cfg = storage.load_case_study("rewire_test")
        moved = next(tc for tc in cfg.transfer_coefficients if tc.flow_id == "F_03_04_2")
        assert moved.process_id == 3
        # no TC left claiming P1 owns a flow it doesn't source
        assert all(
            tc.process_id
            == next(f for f in cfg.flows if f.id == tc.flow_id).from_process
            for tc in cfg.transfer_coefficients
        )

    def test_rewire_off_input_drops_flow_data_and_composition(self, client):
        storage.save_case_study(_rewire_study())
        # move the input flow's source from P0 (Input) to P2 (Pass-through)
        client.post(
            "/rewire_test/flows/F_00_01/edit",
            data={"name": "in", "from_process": 2, "to_process": 1},
        )
        cfg = storage.load_case_study("rewire_test")
        assert cfg.flow_data == []
        assert cfg.flow_compositions == []
        assert _errors(cfg) == []


# ══════════════════════════════════════════════════════════════════════════════
# Convention-ID validation (Finding 8)
# ══════════════════════════════════════════════════════════════════════════════


class TestConventionIdValidation:
    def _study(self, client, name="conv_test"):
        client.post("/new", data={"name": name, "elements": "material"})
        for pname, logic in [("A", "Input"), ("B", "Splitter"), ("C", "Output")]:
            client.post(
                f"/{name}/processes/new",
                data={"name": pname, "logic": logic, "stock": "No_Stock"},
            )
        return name

    def test_new_flow_rejects_mismatched_convention_id(self, client):
        n = self._study(client)
        r = client.post(
            f"/{n}/flows/new",
            data={"id": "F_03_04", "name": "fake", "from_process": 1, "to_process": 2},
        )
        assert r.status_code == 400
        assert storage.load_case_study(n).flows == []

    def test_edit_flow_rejects_mismatched_convention_id(self, client):
        n = self._study(client)
        client.post(
            f"/{n}/flows/new",
            data={"name": "", "from_process": 1, "to_process": 2},
        )
        r = client.post(
            f"/{n}/flows/F_01_02/edit",
            data={"id": "F_09_17", "name": "x", "from_process": 1, "to_process": 2},
        )
        assert r.status_code == 400
        assert {f.id for f in storage.load_case_study(n).flows} == {"F_01_02"}

    def test_custom_non_convention_id_still_allowed(self, client):
        n = self._study(client)
        r = client.post(
            f"/{n}/flows/new",
            data={"id": "MySpecialFlow", "name": "ok", "from_process": 1, "to_process": 2},
            follow_redirects=False,
        )
        assert r.status_code == 303


# ══════════════════════════════════════════════════════════════════════════════
# Process logic change: BOM prune + Input strand cleanup (Findings 9, 11a)
# ══════════════════════════════════════════════════════════════════════════════


class TestLogicChangeCleanup:
    def test_logic_change_away_from_bom_drops_entry(self, client):
        from systemdefiner.models.config_schema import BomAssemblyEntry, BomAssemblyFlow

        cfg = CaseStudyConfig(
            name="bom_prune",
            processes=[
                Process(id=0, name="Source", logic=ProcessLogic.input),
                Process(
                    id=1,
                    name="Assembler",
                    logic=ProcessLogic.bom_assembler,
                    tc_config=TCConfig.static,
                ),
                Process(id=2, name="Sink", logic=ProcessLogic.output),
            ],
            flows=[
                Flow(id="F_00_01", name="in", from_process=0, to_process=1),
                Flow(id="F_01_02", name="out", from_process=1, to_process=2),
            ],
            bom_assembly=[
                BomAssemblyEntry(
                    process_id=1,
                    flows=[BomAssemblyFlow(flow_id="F_01_02", output_flow_type="target_Product")],
                )
            ],
        )
        storage.save_case_study(cfg)
        client.post(
            "/bom_prune/processes/1/edit",
            data={"name": "Assembler", "logic": "Splitter", "stock": "No_Stock"},
        )
        cfg = storage.load_case_study("bom_prune")
        assert cfg.bom_assembly == []

    def test_logic_change_away_from_input_drops_stranded_data(self, client):
        cfg = CaseStudyConfig(
            name="input_strand",
            processes=[
                Process(id=0, name="Boundary", logic=ProcessLogic.input),
                Process(id=1, name="Importer", logic=ProcessLogic.input),
                Process(id=2, name="Sink", logic=ProcessLogic.output),
            ],
            flows=[
                Flow(id="F_01_02", name="supply", from_process=1, to_process=2),
            ],
            flow_data=[FlowDataEntry(flow_id="F_01_02", values={2025: 50.0})],
            flow_compositions=[FlowComposition(flow_id="F_01_02", values={"material": 1.0})],
        )
        storage.save_case_study(cfg)
        client.post(
            "/input_strand/processes/1/edit",
            data={"name": "Importer", "logic": "Splitter", "stock": "No_Stock"},
        )
        cfg = storage.load_case_study("input_strand")
        assert cfg.flow_data == []
        assert cfg.flow_compositions == []
        assert _errors(cfg) == []

    @staticmethod
    def _substitution_study(name):
        """P1 Input_Substitution (pid != 0): residual F_01_02 carries the demand
        series, consumed F_01_02_2 the substituted share, supply F_02_01 returns."""
        from systemdefiner.models.config_schema import InputSubstitutionParams

        return CaseStudyConfig(
            name=name,
            processes=[
                Process(id=0, name="Boundary", logic=ProcessLogic.input),
                Process(
                    id=1,
                    name="Sub",
                    logic=ProcessLogic.input_substitution,
                    input_substitution=InputSubstitutionParams(
                        supply_flow_ids=["F_02_01"],
                        consumed_flow_id="F_01_02_2",
                        residual_flow_id="F_01_02",
                    ),
                ),
                Process(id=2, name="Use", logic=ProcessLogic.splitter, tc_config=TCConfig.static),
            ],
            flows=[
                Flow(id="F_01_02", name="virgin", from_process=1, to_process=2),
                Flow(id="F_01_02_2", name="substituted", from_process=1, to_process=2),
                Flow(id="F_02_01", name="return", from_process=2, to_process=1),
                Flow(id="F_02_00", name="loss", from_process=2, to_process=0),
            ],
            flow_data=[
                FlowDataEntry(flow_id="F_01_02", values={2025: 100.0}),
                FlowDataEntry(flow_id="F_01_02_2", values={2025: 5.0}),
            ],
            flow_compositions=[
                FlowComposition(flow_id="F_01_02", values={"material": 1.0}),
                FlowComposition(flow_id="F_01_02_2", values={"material": 1.0}),
            ],
        )

    _IS_FORM = {
        "name": "Sub",
        "logic": "Input_Substitution",
        "stock": "No_Stock",
        "input_substitution_consumed_flow_id": "F_01_02_2",
        "input_substitution_supply_0": "F_02_01",
        "input_substitution_residual_flow_id": "F_01_02",
    }

    def test_resaving_input_substitution_keeps_its_demand_series(self, client):
        """Review 2026-10-07 #8: the 'logic left Input' purge treated
        Input_Substitution as non-input and deleted the demand series on its
        residual outflow on every save."""
        storage.save_case_study(self._substitution_study("is_resave"))
        client.post("/is_resave/processes/1/edit", data=self._IS_FORM)
        cfg = storage.load_case_study("is_resave")
        # The demand series on the residual flow survives; a series on the
        # consumed flow is stranded (the Input Data editor never offers it).
        assert [fd.flow_id for fd in cfg.flow_data] == ["F_01_02"]
        # Every Input_Substitution outflow keeps its composition.
        assert sorted(fc.flow_id for fc in cfg.flow_compositions) == [
            "F_01_02", "F_01_02_2",
        ]

    def test_logic_change_away_from_input_substitution_drops_its_data(self, client):
        storage.save_case_study(self._substitution_study("is_leave"))
        client.post(
            "/is_leave/processes/1/edit",
            data={"name": "Sub", "logic": "Splitter", "stock": "No_Stock"},
        )
        cfg = storage.load_case_study("is_leave")
        assert cfg.flow_data == []
        assert cfg.flow_compositions == []


# ══════════════════════════════════════════════════════════════════════════════
# Excel re-import merge semantics (Finding 10)
# ══════════════════════════════════════════════════════════════════════════════


class TestImportMerge:
    def _study_with_bom_and_tcs(self, name="import_merge") -> CaseStudyConfig:
        from systemdefiner.models.config_schema import BomAssemblyEntry, BomAssemblyFlow

        return CaseStudyConfig(
            name=name,
            processes=[
                Process(id=0, name="Source", logic=ProcessLogic.input),
                Process(
                    id=1,
                    name="Assembler",
                    logic=ProcessLogic.bom_assembler,
                    tc_config=TCConfig.static,
                ),
                Process(
                    id=2, name="Sorter", logic=ProcessLogic.splitter, tc_config=TCConfig.static
                ),
                Process(id=3, name="Sink", logic=ProcessLogic.output),
            ],
            flows=[
                Flow(id="F_00_01", name="in", from_process=0, to_process=1),
                Flow(id="F_01_02", name="mid", from_process=1, to_process=2),
                Flow(id="F_02_03", name="out", from_process=2, to_process=3),
            ],
            transfer_coefficients=[
                TransferCoefficient(
                    process_id=2, flow_id="F_02_03", tc_type="static", values={"material": 1.0}
                ),
            ],
            bom_assembly=[
                BomAssemblyEntry(
                    process_id=1,
                    flows=[BomAssemblyFlow(flow_id="F_01_02", output_flow_type="target_Product")],
                )
            ],
        )

    def test_import_without_bom_sheet_keeps_bom(self, client):
        from conftest import make_excel_bytes

        storage.save_case_study(self._study_with_bom_and_tcs())
        # the minimal workbook has no BOM sheet and reuses the same topology
        xlsx = make_excel_bytes(
            processes=[
                {"id": 0, "name": "Source", "logic": "Input"},
                {"id": 1, "name": "Assembler", "logic": "BOM_Assembler"},
                {"id": 2, "name": "Sorter", "logic": "Splitter"},
                {"id": 3, "name": "Sink", "logic": "Output"},
            ],
            flows=[
                {"id": "F_00_01", "name": "in", "from": 0, "to": 1},
                {"id": "F_01_02", "name": "mid", "from": 1, "to": 2},
                {"id": "F_02_03", "name": "out", "from": 2, "to": 3},
            ],
        )
        client.post(
            "/import_merge/import",
            files={"file": ("t.xlsx", xlsx, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        cfg = storage.load_case_study("import_merge")
        assert len(cfg.bom_assembly) == 1  # NOT wiped by a BOM-less workbook

    def test_import_purges_tcs_for_vanished_flows(self, client):
        from conftest import make_excel_bytes

        storage.save_case_study(self._study_with_bom_and_tcs())
        # new topology drops F_02_03 entirely
        xlsx = make_excel_bytes(
            processes=[
                {"id": 0, "name": "Source", "logic": "Input"},
                {"id": 1, "name": "Sink", "logic": "Output"},
            ],
            flows=[{"id": "F_00_01", "name": "in", "from": 0, "to": 1}],
        )
        client.post(
            "/import_merge/import",
            files={"file": ("t.xlsx", xlsx, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        cfg = storage.load_case_study("import_merge")
        assert cfg.transfer_coefficients == []
        assert _errors(cfg) == []

    def test_import_rejects_duplicate_process_ids(self, client):
        from conftest import make_excel_bytes

        storage.save_case_study(self._study_with_bom_and_tcs())
        xlsx = make_excel_bytes(
            processes=[
                {"id": 0, "name": "A", "logic": "Input"},
                {"id": 0, "name": "B", "logic": "Output"},
            ],
            flows=[{"id": "F_00_00", "name": "loop", "from": 0, "to": 0}],
        )
        r = client.post(
            "/import_merge/import",
            files={"file": ("t.xlsx", xlsx, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        assert r.status_code == 422
        # the stored study is untouched
        cfg = storage.load_case_study("import_merge")
        assert len(cfg.processes) == 4


# ══════════════════════════════════════════════════════════════════════════════
# Element rename / reorder / delete cascade (Finding 4)
# ══════════════════════════════════════════════════════════════════════════════


def _element_study(name="elem_test") -> CaseStudyConfig:
    """Elements material, WC, DM, TC with hierarchy and element-keyed data
    everywhere the schema allows."""
    return CaseStudyConfig(
        name=name,
        model={"elements": ["material", "WC", "DM", "TC"]},
        processes=[
            Process(id=0, name="Source", logic=ProcessLogic.input),
            Process(
                id=1,
                name="Reactor",
                logic=ProcessLogic.transformer,
                tc_config=TCConfig.static,
                expected_inflow_composition={"WC": 0.2, "DM": 0.8, "TC": 0.4},
            ),
            Process(
                id=2,
                name="Store",
                logic=ProcessLogic.dsm,
                stock=StockConfig.initial_stock_decay,
            ),
        ],
        flows=[
            Flow(id="F_00_01", name="in", from_process=0, to_process=1),
            Flow(id="F_01_02", name="mid", from_process=1, to_process=2),
        ],
        transfer_coefficients=[
            TransferCoefficient(
                process_id=1,
                flow_id="F_01_02",
                tc_type="static",
                values={"WC": 1.0, "DM": 1.0, "TC": 1.0},
            ),
        ],
        flow_compositions=[
            FlowComposition(
                flow_id="F_00_01",
                values={"material": 1.0, "WC": 0.2, "DM": 0.8, "TC": 0.4},
            )
        ],
        flow_data=[FlowDataEntry(flow_id="F_00_01", element="material", values={2025: 10.0})],
        initial_stocks=[
            InitialStockEntry(
                process_id=2, material_quantity=100.0, composition={"DM": 0.9, "TC": 0.4}
            )
        ],
        element_hierarchy=[
            {"parent": "material", "children": ["WC", "DM"]},
            {"parent": "DM", "children": ["TC"]},
        ],
        scenarios=[
            ScenarioDefinition(
                name="S1",
                modifications=[
                    ScenarioModification(parameter_name="TC_E4_01_02", new_value=0.5)
                ],
            )
        ],
        mc_parameters=[
            McParameter(
                parameter_id="P02_IS_E4_[%](TC)", distribution="normal", mean=0.4, std=0.05
            )
        ],
    )


def _post_elements(client, name, rows, paths):
    """rows: list of (orig, new); paths: list of cell-lists."""
    data = {}
    for i, (orig, new) in enumerate(rows):
        data[f"element_{i}"] = new
        data[f"element_{i}_orig"] = orig
    for i, lvl in enumerate(["Product", "Component", "Material", "Element"]):
        data[f"level_name_{i}"] = lvl
    for pi, cells in enumerate(paths):
        for li, cell in enumerate(cells, 1):
            data[f"path_{pi}_l{li}"] = cell
    return client.post(f"/{name}/elements", data=data)


class TestElementEdits:
    def test_rename_cascades_to_all_keyed_values(self, client):
        storage.save_case_study(_element_study())
        _post_elements(
            client,
            "elem_test",
            rows=[("material", "material"), ("WC", "WC"), ("DM", "DM"), ("TC", "Carbon")],
            paths=[["material", "WC"], ["material", "DM", "TC"]],
        )
        cfg = storage.load_case_study("elem_test")
        assert cfg.model.elements == ["material", "WC", "DM", "Carbon"]
        tc = cfg.transfer_coefficients[0]
        assert "Carbon" in tc.values and "TC" not in tc.values
        comp = cfg.flow_compositions[0]
        assert "Carbon" in comp.values and "TC" not in comp.values
        ist = cfg.initial_stocks[0]
        assert "Carbon" in ist.composition and "TC" not in ist.composition
        reactor = next(p for p in cfg.processes if p.name == "Reactor")
        assert "Carbon" in reactor.expected_inflow_composition
        # hierarchy cells submitted with the stale name were mapped
        dm_rule = next(r for r in cfg.element_hierarchy if r.parent == "DM")
        assert dm_rule.children == ["Carbon"]
        # IS-style MC name follows both position and embedded element name
        assert _mc_names(cfg) == ["P02_IS_E4_[%](Carbon)"]
        # MC cannot sample an initial stock (rightly an error); only the rename
        # of the row is checked here.
        assert [e for e in _errors(cfg) if "initial stock" not in e] == []

    def test_reorder_remaps_positional_parameter_names(self, client):
        storage.save_case_study(_element_study())
        # move TC from position 4 to position 2
        _post_elements(
            client,
            "elem_test",
            rows=[("material", "material"), ("TC", "TC"), ("WC", "WC"), ("DM", "DM")],
            paths=[["material", "WC"], ["material", "DM", "TC"]],
        )
        cfg = storage.load_case_study("elem_test")
        assert cfg.model.elements == ["material", "TC", "WC", "DM"]
        assert _scenario_names(cfg) == ["TC_E2_01_02"]
        assert _mc_names(cfg) == ["P02_IS_E2_[%](TC)"]
        # MC cannot sample an initial stock (rightly an error); only the remap
        # of the row is checked here.
        assert [e for e in _errors(cfg) if "initial stock" not in e] == []

    def test_delete_drops_keys_everywhere(self, client):
        storage.save_case_study(_element_study())
        # remove TC entirely (row not submitted)
        _post_elements(
            client,
            "elem_test",
            rows=[("material", "material"), ("WC", "WC"), ("DM", "DM")],
            paths=[["material", "WC"], ["material", "DM", "TC"]],
        )
        cfg = storage.load_case_study("elem_test")
        assert cfg.model.elements == ["material", "WC", "DM"]
        assert "TC" not in cfg.transfer_coefficients[0].values
        assert "TC" not in cfg.flow_compositions[0].values
        assert "TC" not in cfg.initial_stocks[0].composition
        # the hierarchy row ending in the removed element lost that cell
        assert all("TC" not in r.children and r.parent != "TC" for r in cfg.element_hierarchy)
        # element-key errors are gone; only the now-dangling scenario/MC names
        # remain flagged (nothing can guess what they should point at)
        assert all("unknown element" not in m for m in _errors(cfg))


# ══════════════════════════════════════════════════════════════════════════════
# Hardening (Finding 12)
# ══════════════════════════════════════════════════════════════════════════════


class TestHardening:
    def test_dsm_category_rows_survive_index_gaps(self, client):
        client.post("/new", data={"name": "gap_dsm", "elements": "material"})
        # rows 0 and 2 submitted, row 1 missing (client-side removal without
        # reindex) — the old sequential parser dropped everything past the gap
        client.post(
            "/gap_dsm/processes/new",
            data={
                "name": "Store", "logic": "DSM", "stock": "Stock",
                "dsm_cat_0_name": "Short", "dsm_cat_0_inflow_split": "40",
                "dsm_cat_0_lifetime_type": "Normal", "dsm_cat_0_lifetime_mean": "5",
                "dsm_cat_2_name": "Long", "dsm_cat_2_inflow_split": "60",
                "dsm_cat_2_lifetime_type": "Normal", "dsm_cat_2_lifetime_mean": "50",
            },
        )
        cfg = storage.load_case_study("gap_dsm")
        cats = cfg.processes[0].dsm.categories
        assert [c.name for c in cats] == ["Short", "Long"]

    def test_hierarchy_cycle_does_not_hang_pages(self, client):
        cfg = CaseStudyConfig(
            name="cycle_test",
            model={"elements": ["material", "A", "B"]},
            element_hierarchy=[
                {"parent": "A", "children": ["B"]},
                {"parent": "B", "children": ["A"]},
            ],
        )
        storage.save_case_study(cfg)
        r = client.get("/cycle_test/elements")
        assert r.status_code == 200  # previously an infinite loop
        errs = _errors(storage.load_case_study("cycle_test"))
        assert any("cycle" in m for m in errs)

    def test_scenario_name_with_slash_rejected(self, client):
        client.post("/new", data={"name": "slash_test", "elements": "material"})
        r = client.post(
            "/slash_test/scenarios/new", data={"scenario_name": "A/B"}
        )
        assert r.status_code == 400
        assert storage.load_case_study("slash_test").scenarios == []

    def test_dynamic_tc_save_with_pathological_flow_id(self, client):
        # A custom flow ID containing "_idx_" used to mis-bucket the generic
        # regex parser. Field keys are now anchored on the real flow IDs.
        cfg = CaseStudyConfig(
            name="weird_fid",
            model={"elements": ["material", "WC"]},
            processes=[
                Process(id=0, name="Source", logic=ProcessLogic.input),
                Process(
                    id=1, name="Sorter", logic=ProcessLogic.splitter,
                    tc_config=TCConfig.dynamic,
                ),
                Process(id=2, name="Sink", logic=ProcessLogic.output),
            ],
            flows=[
                Flow(id="F_00_01", name="in", from_process=0, to_process=1),
                Flow(id="my_idx_1", name="odd", from_process=1, to_process=2),
            ],
        )
        storage.save_case_study(cfg)
        client.post(
            "/weird_fid/tcs/1",
            data={
                "tc_my_idx_1_year_0": "2025",
                "tc_my_idx_1_idx_0_material": "1.0",
            },
        )
        cfg = storage.load_case_study("weird_fid")
        tc = next(t for t in cfg.transfer_coefficients if t.flow_id == "my_idx_1")
        assert tc.time_series[0].year == 2025
        assert tc.time_series[0].values == {"material": 1.0}


# ══════════════════════════════════════════════════════════════════════════════
# Hierarchy editor render→save round trip (T16 save-loop corruption)
# ══════════════════════════════════════════════════════════════════════════════


def _edges(cfg) -> set:
    return {(r.parent, c) for r in cfg.element_hierarchy for c in r.children}


def _elements_form_payload(cfg) -> dict:
    """Exactly what the browser submits after opening /elements untouched:
    element rows with _orig, level names (grown to max path depth like the
    template's init() does), and one path_{i}_l{j} field per rendered cell."""
    from systemdefiner.routers.elements import _rules_to_paths

    data = {}
    for i, elem in enumerate(cfg.model.elements):
        data[f"element_{i}"] = elem
        data[f"element_{i}_orig"] = elem
    paths = _rules_to_paths(cfg.element_hierarchy)
    max_depth = max((len(p) for p in paths), default=0)
    level_names = list(cfg.model.hierarchy_level_names)
    while len(level_names) < max_depth:
        level_names.append(f"Level {len(level_names) + 1}")
    for i, name in enumerate(level_names):
        data[f"level_name_{i}"] = name
    n_cols = max(len(level_names), 1)
    for pi, p in enumerate(paths):
        cells = list(p) + [""] * (n_cols - len(p))
        for li, cell in enumerate(cells, 1):
            data[f"path_{pi}_l{li}"] = cell
    return data


class TestHierarchyRoundTrip:
    """A plain open→Save on the elements page must never change the stored
    hierarchy — even a *damaged* one. A child with two parents used to be
    rendered under only its last parent; saving then destroyed the other
    edge and re-rooted the subtree, compounding into deep chains and
    auto-added level columns on every save (observed live on T16)."""

    def _study(self, name, hierarchy, elements, levels=None) -> CaseStudyConfig:
        cfg = CaseStudyConfig(
            name=name,
            model={
                "elements": elements,
                "hierarchy_level_names": levels or ["Product", "Component"],
            },
            element_hierarchy=hierarchy,
        )
        storage.save_case_study(cfg)
        return storage.load_case_study(name)

    def _save_n(self, client, name, n=3):
        for _ in range(n):
            cfg = storage.load_case_study(name)
            client.post(f"/{name}/elements", data=_elements_form_payload(cfg))
        return storage.load_case_study(name)

    def test_clean_tree_round_trip_is_stable(self, client):
        cfg = self._study(
            "hier_clean",
            [
                {"parent": "material", "children": ["A", "B"]},
                {"parent": "A", "children": ["C", "D"]},
                {"parent": "C", "children": ["E"]},
            ],
            ["material", "A", "B", "C", "D", "E"],
            levels=["L1", "L2", "L3", "L4"],
        )
        before = _edges(cfg)
        after = self._save_n(client, "hier_clean")
        assert _edges(after) == before
        assert after.model.hierarchy_level_names == ["L1", "L2", "L3", "L4"]

    def test_multi_parent_edge_survives_saves(self, client):
        # C has two parents (A and B) — a damaged state the checker flags.
        # Every save must preserve BOTH edges, not silently re-root C.
        cfg = self._study(
            "hier_multi",
            [
                {"parent": "material", "children": ["A", "B"]},
                {"parent": "A", "children": ["C"]},
                {"parent": "B", "children": ["C"]},
                {"parent": "C", "children": ["D"]},
            ],
            ["material", "A", "B", "C", "D"],
            levels=["L1", "L2", "L3", "L4"],
        )
        before = _edges(cfg)
        after = self._save_n(client, "hier_multi")
        assert _edges(after) == before
        # no phantom level growth either
        assert len(after.model.hierarchy_level_names) == 4
        # the defect stays visible to the user
        assert any("multiple parents" in m for m in _errors(after))

    def test_elements_page_ships_rules_panel_and_validator(self, client):
        # The live rule-feedback UI: rules panel, client-side validator, and
        # the submit guard must all be present in the rendered page.
        self._study(
            "hier_ui",
            [{"parent": "material", "children": ["A"]}],
            ["material", "A"],
        )
        html = client.get("/hier_ui/elements").text
        assert "Rules: what the hierarchy can and cannot express" in html
        assert "function validateMatrix()" in html
        assert "renderMatrixFeedback" in html
        assert "addEventListener('submit'" in html

    def test_duplicate_parent_rules_render_all_children(self, client):
        # Two rules for the same parent (importable state) used to overwrite
        # each other at render time, dropping edges on the next save.
        cfg = self._study(
            "hier_dup",
            [
                {"parent": "material", "children": ["A"]},
                {"parent": "material", "children": ["B"]},
            ],
            ["material", "A", "B"],
        )
        before = _edges(cfg)
        after = self._save_n(client, "hier_dup")
        assert _edges(after) == before


# ══════════════════════════════════════════════════════════════════════════════
# Round trip over the real case studies: save-time normalization must not
# introduce new consistency errors and must be idempotent
# ══════════════════════════════════════════════════════════════════════════════

import re as _re
from pathlib import Path as _Path

_REAL_STUDIES = _Path(__file__).parents[2] / "01_data" / "01_input" / "case_studies"

# Only the tutorial studies are git-tracked and shipped (see .gitignore whitelist
# `case_studies/T[0-9][0-9]_*` plus T05b). Every other folder under case_studies/ is
# local, gitignored user data that may use process-logic types not on public main
# (e.g. Input_Substitution on the WEEE track) — including those here would make this
# test fail on a developer's machine while passing in CI. Match the shipped whitelist.
_TRACKED_STUDY_RE = _re.compile(r"^T\d{2}[A-Za-z]?_")


@pytest.mark.skipif(not _REAL_STUDIES.is_dir(), reason="case_studies dir missing")
def test_tracked_studies_round_trip(isolated_case_studies):
    checked = 0
    for folder in sorted(_REAL_STUDIES.iterdir()):
        if not _TRACKED_STUDY_RE.match(folder.name):
            continue
        src = folder / "config.yaml"
        if not src.exists():
            continue
        dst = isolated_case_studies / folder.name
        dst.mkdir(parents=True, exist_ok=True)
        (dst / "config.yaml").write_text(
            src.read_text(encoding="utf-8"), encoding="utf-8"
        )
        cfg = storage.load_case_study(folder.name)
        errors_before = set(_errors(cfg))
        storage.save_case_study(cfg)  # applies normalization
        cfg2 = storage.load_case_study(folder.name)
        errors_after = set(_errors(cfg2))
        assert errors_after <= errors_before, (
            f"{folder.name}: save-time normalization introduced new errors: "
            f"{sorted(errors_after - errors_before)}"
        )
        storage.save_case_study(cfg2)
        assert storage.load_case_study(folder.name) == cfg2, (
            f"{folder.name}: save/load is not idempotent"
        )
        checked += 1
    assert checked >= 16  # at least the tutorial studies
