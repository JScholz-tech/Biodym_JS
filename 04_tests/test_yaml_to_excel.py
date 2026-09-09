# -*- coding: utf-8 -*-
"""Regression tests for data_loader.yaml_to_excel_dataframes."""

import textwrap

import data_loader


def _write_yaml(tmp_path, body: str) -> str:
    p = tmp_path / "config.yaml"
    p.write_text(textwrap.dedent(body), encoding="utf-8")
    return str(p)


def test_dangling_tc_is_skipped_not_exported_as_junk(tmp_path, capsys):
    """A TC referencing a missing flow used to fall back to 0→0 endpoints, so
    every dangling TC exported the same junk TC_E*_00_00 name — two of them
    then crashed the dynamic-TC loader with duplicate year labels (observed
    live on heatpumps_2 after flow IDs were renamed by hand in the YAML)."""
    yaml_path = _write_yaml(
        tmp_path,
        """
        name: dangling_tc
        model:
          start_year: 2020
          end_year: 2025
          elements: [material, WC]
        processes:
        - {id: 0, name: Source, logic: Input, stock: No_Stock, tc_config: No TC}
        - {id: 1, name: Sorter, logic: Splitter, stock: No_Stock, tc_config: Dynamic}
        - {id: 2, name: Sink, logic: Output, stock: No_Stock, tc_config: No TC}
        flows:
        - {id: F_00_01, name: in, from_process: 0, to_process: 1}
        - {id: F_01_02, name: out, from_process: 1, to_process: 2}
        transfer_coefficients:
        - process_id: 1
          flow_id: F_01_02
          tc_type: dynamic
          time_series:
          - {year: 2020, values: {material: 1.0}}
        # two dangling TCs — both would have collided on TC_00_00 / year 2020
        - process_id: 1
          flow_id: F_99_98
          tc_type: dynamic
          time_series:
          - {year: 2020, values: {material: 0.5}}
        - process_id: 1
          flow_id: F_99_97
          tc_type: dynamic
          time_series:
          - {year: 2020, values: {material: 0.5}}
        - process_id: 1
          flow_id: F_99_96
          tc_type: static
          values: {material: 1.0}
        """,
    )
    sheets = data_loader.yaml_to_excel_dataframes(yaml_path)

    dyn = sheets["2_3_dynamic_TCs"]
    assert len(dyn) == 1  # only the valid TC survives
    assert dyn.iloc[0]["Flow_ID"] == "F_01_02"
    assert not any("00_00" in str(v) for v in dyn.get("E1_TC_ID", []))

    static = sheets["2_2_static_TCs"]
    assert len(static) == 0  # the dangling static TC is skipped too

    out = capsys.readouterr().out
    assert "missing flow 'F_99_98'" in out
    assert "missing flow 'F_99_96'" in out


def test_fomp_parameter_keys_match_what_calculate_fomp_reads(tmp_path):
    """calculate_fomp() (engine/fomp_model.py) reads verbose parameter names
    ("Inflow_fraction_f (Labile pool)", "decay_k1 (Labile pool)",
    "decay_k2 (Recalcitrant pool)") via .get(key, default) with a silent
    fallback. yaml_to_excel_dataframes() previously emitted short keys
    ("f_labile"/"k_labile"/"k_recalcitrant") that calculate_fomp never
    recognized, so every YAML-only FOMP study silently got default decay
    parameters instead of its configured values. Assert the configured
    values round-trip under the exact keys calculate_fomp looks up."""
    yaml_path = _write_yaml(
        tmp_path,
        """
        name: fomp_key_roundtrip
        model:
          start_year: 2020
          end_year: 2025
          elements: [material, TC]
        processes:
        - {id: 0, name: Source, logic: Input, stock: No_Stock, tc_config: No TC}
        - id: 1
          name: Decay
          logic: FOMP
          stock: Stock
          tc_config: No TC
          fomp:
            f_labile: 0.3
            k_labile: 0.2
            k_recalcitrant: 0.05
            outflow_id: F_01_02
            outflow_id_2: F_01_03
        - {id: 2, name: Atmosphere, logic: Output, stock: No_Stock, tc_config: No TC}
        - {id: 3, name: Nutrient_Cycle, logic: Output, stock: No_Stock, tc_config: No TC}
        flows:
        - {id: F_00_01, name: in, from_process: 0, to_process: 1}
        - {id: F_01_02, name: carbon_out, from_process: 1, to_process: 2}
        - {id: F_01_03, name: env_out, from_process: 1, to_process: 3}
        """,
    )
    sheets = data_loader.yaml_to_excel_dataframes(yaml_path)

    fomp_df = sheets["3_2_Definition_FOMP"]
    values = dict(zip(fomp_df["Parameter_Name"], fomp_df["Value"]))

    assert values["Inflow_fraction_f (Labile pool)"] == 0.3
    assert values["decay_k1 (Labile pool)"] == 0.2
    assert values["decay_k2 (Recalcitrant pool)"] == 0.05
    assert values["output_carbon_id"] == "F_01_02"
    assert values["output_environmental_id"] == "F_01_03"
    # The short keys the bug used to emit must not reappear.
    assert "f_labile" not in fomp_df["Parameter_Name"].values
    assert "k_labile" not in fomp_df["Parameter_Name"].values
    assert "k_recalcitrant" not in fomp_df["Parameter_Name"].values


def test_aggregate_tc_names_are_unchanged_by_the_inflow_column(tmp_path):
    """A TC with no inflow_id must still emit the legacy TC_E{n}_{from}_{to}.

    This is what keeps every existing golden reference byte-identical: the
    ``_via{pid}`` marker is *appended*, never woven into the middle, and a blank
    ``inflow_id`` appends nothing at all.
    """
    yaml_path = _write_yaml(
        tmp_path,
        """
        name: aggregate_tc
        model:
          start_year: 2020
          end_year: 2025
          elements: [material, WC]
        processes:
        - {id: 0, name: Source, logic: Input, stock: No_Stock, tc_config: No TC}
        - {id: 1, name: Sorter, logic: Splitter, stock: No_Stock, tc_config: Static}
        - {id: 2, name: Sink, logic: Output, stock: No_Stock, tc_config: No TC}
        flows:
        - {id: F_00_01, name: in, from_process: 0, to_process: 1}
        - {id: F_01_02, name: out, from_process: 1, to_process: 2}
        transfer_coefficients:
        - process_id: 1
          flow_id: F_01_02
          tc_type: static
          values: {material: 1.0}
        """,
    )
    static = data_loader.yaml_to_excel_dataframes(yaml_path)["2_2_static_TCs"]

    assert list(static["E1_TC_ID"]) == ["TC_E1_01_02"]
    # The column exists (so the loader can always look for it) but is empty.
    assert "Inflow_Process_ID" in static.columns
    assert static["Inflow_Process_ID"].isna().all()


def test_input_specific_tc_emits_via_name_and_inflow_column(tmp_path):
    """Two inflows to one outflow become two rows with distinct TC names.

    The ``via`` index is the *source process* of the named inflow flow, matching
    the existing convention that TC names key on process endpoints.
    """
    yaml_path = _write_yaml(
        tmp_path,
        """
        name: input_specific_tc
        model:
          start_year: 2020
          end_year: 2025
          elements: [material, WC]
        processes:
        - {id: 0, name: Source A, logic: Input, stock: No_Stock, tc_config: No TC}
        - {id: 1, name: Sorter, logic: Splitter_InputSpecific, stock: No_Stock, tc_config: Static}
        - {id: 2, name: Sink, logic: Output, stock: No_Stock, tc_config: No TC}
        - {id: 3, name: Source B, logic: Input, stock: No_Stock, tc_config: No TC}
        flows:
        - {id: F_00_01, name: in a, from_process: 0, to_process: 1}
        - {id: F_03_01, name: in b, from_process: 3, to_process: 1}
        - {id: F_01_02, name: out, from_process: 1, to_process: 2}
        transfer_coefficients:
        - process_id: 1
          flow_id: F_01_02
          inflow_id: F_00_01
          tc_type: static
          values: {material: 1.0}
        - process_id: 1
          flow_id: F_01_02
          inflow_id: F_03_01
          tc_type: static
          values: {material: 1.0}
        """,
    )
    static = data_loader.yaml_to_excel_dataframes(yaml_path)["2_2_static_TCs"]

    assert list(static["E1_TC_ID"]) == ["TC_E1_01_02_via00", "TC_E1_01_02_via03"]
    assert list(static["Inflow_Process_ID"]) == [0, 3]


def test_tc_naming_via_marker_is_appended():
    """Pin the name format itself, independently of any YAML round trip."""
    assert data_loader._tc_param_name(1, 9, 27) == "TC_E1_09_27"
    assert data_loader._tc_param_name(1, 9, 27, 10) == "TC_E1_09_27_via10"
    # Zero-padded on every index, including via — P0 is a real process.
    assert data_loader._tc_param_name(2, 1, 2, 0) == "TC_E2_01_02_via00"


def test_unknown_inflow_id_degrades_to_aggregate_with_a_warning(tmp_path, capsys):
    """A TC naming a nonexistent inflow must not emit a via pointing nowhere."""
    yaml_path = _write_yaml(
        tmp_path,
        """
        name: bad_inflow
        model:
          start_year: 2020
          end_year: 2025
          elements: [material, WC]
        processes:
        - {id: 0, name: Source, logic: Input, stock: No_Stock, tc_config: No TC}
        - {id: 1, name: Sorter, logic: Splitter_InputSpecific, stock: No_Stock, tc_config: Static}
        - {id: 2, name: Sink, logic: Output, stock: No_Stock, tc_config: No TC}
        flows:
        - {id: F_00_01, name: in, from_process: 0, to_process: 1}
        - {id: F_01_02, name: out, from_process: 1, to_process: 2}
        transfer_coefficients:
        - process_id: 1
          flow_id: F_01_02
          inflow_id: F_77_01
          tc_type: static
          values: {material: 1.0}
        """,
    )
    static = data_loader.yaml_to_excel_dataframes(yaml_path)["2_2_static_TCs"]

    assert list(static["E1_TC_ID"]) == ["TC_E1_01_02"]
    assert "F_77_01" in capsys.readouterr().out
