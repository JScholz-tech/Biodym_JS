# -*- coding: utf-8 -*-
"""Tests for the input-specific transfer-coefficient process logics.

``Splitter_InputSpecific`` and ``Transformer_InputSpecific`` compute

    outflow_o = SUM over inflows i of ( inflow_i * TC[i][o] )

with each inflow's coefficients summing to 1, instead of applying one
coefficient per outflow to the summed inflow. The tests below pin three things:

1. the new logics are a strict *generalisation* -- given identical rows per
   inflow they reproduce the old behaviour (the equivalence tests);
2. they actually route by origin when the rows differ (the behaviour tests);
3. the failure modes stay loud (missing rows warn, MC/scenario use is refused).

Fixtures live in ``01_data/01_input/case_studies/T02b…``/``T02c…``/``T02d…``/
``T02e…``/``T03b…``. They are named ``T0Nx_`` rather than ``T0N_`` so the golden
regression glob (``T[0-9][0-9]_*``) does not pick them up -- they are equivalence
fixtures, not tutorials, and carry no ``.npz`` reference.
"""

import os
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "02_src"))

import golden_utils  # noqa: E402

CASE_STUDIES = os.path.join(
    os.path.dirname(__file__), "..", "01_data", "01_input", "case_studies"
)


def _config(name):
    return os.path.join(CASE_STUDIES, name, "config.yaml")


def _solve(name):
    """Solve one case study and return {flow/stock key: ndarray}."""
    mfa_system, _dsm_details, _solver_info = golden_utils.run_case_study_yaml(
        _config(name)
    )
    return golden_utils.collect_result_arrays(mfa_system)


def _flow(arrays, flow_id):
    return arrays[f"flow/{flow_id}"]


# ── Equivalence: the new logics must not move an existing model ───────────────


def test_single_inflow_is_bit_identical_to_aggregate():
    """One inflow => the input-specific path is the aggregate path, exactly.

    Bit-exact, not merely close. With a single inflow the contribution list has
    one entry and is used as the accumulator directly, so the arithmetic is the
    same expression tree the plain Splitter evaluates. If this test degrades to
    "almost equal", someone has changed the kernel -- most likely by
    simplifying ``out_mat * (elem/mat)`` to ``elem * tc``, which is
    algebraically equal but not equal in floating point.
    """
    aggregate = _solve("T02_Splitting_a_flow")
    specific = _solve("T02b_Splitter_InputSpecific_SingleInflow")

    assert set(aggregate) == set(specific)
    for key, expected in aggregate.items():
        np.testing.assert_array_equal(
            specific[key], expected, err_msg=f"{key} diverged"
        )


def test_multi_inflow_degenerate_matches_aggregate():
    """Identical rows across two inflows reproduce the aggregate result.

    Close, but deliberately *not* bit-exact: the aggregate Splitter computes
    ``(sum_i mat_i * tc) * (sum_i elem_i / sum_i mat_i)`` while the
    input-specific one computes ``sum_i (mat_i * tc * elem_i / mat_i)``. The two
    differ in the last bits once the inflows have different compositions, which
    these fixtures deliberately do.
    """
    aggregate = _solve("T02d_Splitter_MultiInflow_Aggregate")
    specific = _solve("T02c_Splitter_InputSpecific_MultiInflow")

    assert set(aggregate) == set(specific)
    for key, expected in aggregate.items():
        np.testing.assert_allclose(
            specific[key], expected, rtol=1e-12, atol=0,
            err_msg=f"{key} diverged beyond floating-point tolerance",
        )


# ── Behaviour: routing by origin ─────────────────────────────────────────────


def test_routing_differs_by_origin():
    """Each inflow is routed by its own row, and mass is conserved.

    Inflow A is 100 Mg split 0.3/0.7; inflow B is 60 Mg split 0.8/0.2, so

        to Sink A = 100*0.3 + 60*0.8 = 78
        to Sink B = 100*0.7 + 60*0.2 = 82

    A plain Splitter cannot produce this pair for any single coefficient: it
    would need 78/160 = 0.4875 and 82/160 = 0.5125 of the blended 160 Mg, which
    is a different model, not the same one written differently.
    """
    arrays = _solve("T02e_Splitter_InputSpecific_Routing")
    mat = 0  # material is element index 0

    to_sink_a = _flow(arrays, "F_01_02")[:, mat]
    to_sink_b = _flow(arrays, "F_01_03")[:, mat]

    np.testing.assert_allclose(to_sink_a, 78.0, rtol=1e-12)
    np.testing.assert_allclose(to_sink_b, 82.0, rtol=1e-12)

    inflow_total = (
        _flow(arrays, "F_00_01")[:, mat] + _flow(arrays, "F_04_01")[:, mat]
    )
    np.testing.assert_allclose(to_sink_a + to_sink_b, inflow_total, rtol=1e-12)


def test_composition_follows_its_own_inflow():
    """An outflow's composition reflects the inflows weighted by their own rows.

    This is the part a plain Splitter gets wrong when inflows differ: it blends
    all inflows into one composition first. Inflow A is 50% water, inflow B is
    10% water, and Sink A draws 30 Mg from A and 48 Mg from B, so its water is
    30*0.5 + 48*0.1 = 19.8 Mg -- not 78 * (the blended 35% water) = 27.3.
    """
    arrays = _solve("T02e_Splitter_InputSpecific_Routing")
    wc = 1  # elements are [material, WC, DM, TC]

    np.testing.assert_allclose(_flow(arrays, "F_01_02")[:, wc], 19.8, rtol=1e-12)


def test_transformer_derives_material_and_exhaustive_parents():
    """Per-element coefficients, then one hierarchy pass over the summed result.

    Feed A is 100 Mg at 30% water, feed B is 50 Mg at 60% water. A is fully
    dried, B half-dried, so vapour carries 30*1.0 + 30*0.5 = 45 Mg of water and
    the product keeps the remaining 15 Mg plus all 90 Mg of dry matter.

    Also asserts the invariants the hierarchy pass exists to maintain, which is
    what makes running it once *after* summing the per-inflow contributions
    correct rather than approximate.
    """
    arrays = _solve("T03b_Transformer_InputSpecific")
    mat, wc, dm, tc = 0, 1, 2, 3

    vapour = _flow(arrays, "F_01_02")
    product = _flow(arrays, "F_01_03")

    np.testing.assert_allclose(vapour[:, wc], 45.0, rtol=1e-12)
    np.testing.assert_allclose(product[:, wc], 15.0, rtol=1e-12)
    np.testing.assert_allclose(product[:, dm], 90.0, rtol=1e-12)
    np.testing.assert_allclose(vapour[:, dm], 0.0, atol=1e-12)

    for name, out in (("vapour", vapour), ("product", product)):
        # material = WC + DM (the top-level elements)
        np.testing.assert_allclose(
            out[:, mat], out[:, wc] + out[:, dm], rtol=1e-12,
            err_msg=f"{name}: material is not the sum of its top-level children",
        )
        # TC is a child of DM and must not exceed it
        assert np.all(out[:, tc] <= out[:, dm] + 1e-9), (
            f"{name}: carbon exceeds the dry matter containing it"
        )


# ── Failure modes stay loud ──────────────────────────────────────────────────


def test_missing_inflow_row_warns(tmp_path):
    """An inflow with no row of its own (and no aggregate fallback) is reported.

    Silence here would mean mass entering the process and never leaving it.
    ``enhanced_input_validation`` cannot catch it: it only checks that *some*
    inflow is non-zero.
    """
    import shutil

    import yaml

    src = os.path.join(CASE_STUDIES, "T02e_Splitter_InputSpecific_Routing")
    dst = tmp_path / "broken"
    shutil.copytree(src, dst)

    cfg_path = dst / "config.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    # Drop every row belonging to inflow B, leaving it unrouted.
    cfg["transfer_coefficients"] = [
        tc for tc in cfg["transfer_coefficients"] if tc.get("inflow_id") != "F_04_01"
    ]
    cfg_path.write_text(yaml.dump(cfg, sort_keys=False), encoding="utf-8")

    with pytest.warns(UserWarning, match=r"no transfer coefficients for the inflow"):
        golden_utils.run_case_study_yaml(str(cfg_path))


def test_mc_normalisation_is_per_inflow_row():
    """Sampled coefficients are renormalised within one inflow, not across the matrix.

    The failure this guards is silent by construction. ``normalize_tc_updates``
    groups a process's TC draws and rescales the group to sum to 1. Group the
    whole inflow x outflow matrix together and every coefficient is scaled by
    roughly 1/n_inflows -- and the "covers N of M outgoing flows" guard cannot
    catch it, because that group is *larger* than the outflow count rather than
    smaller. The result is plausible numbers and a broken mass balance.

    Here P1 has two inflows and two outflows. Each row is drawn away from 1
    (0.6/0.6 and 0.2/0.2); correct behaviour normalises each row to 0.5/0.5. The
    matrix-wide alternative would give 0.375/0.375/0.125/0.125, which sums to 1
    across all four and routes only half of each inflow.
    """
    from engine.mc_simulation import normalize_tc_updates

    mfa = _FakeSystem(
        flows=[
            _FakeFlow("F_00_01", 0, 1),
            _FakeFlow("F_04_01", 4, 1),
            _FakeFlow("F_01_02", 1, 2),
            _FakeFlow("F_01_03", 1, 3),
        ]
    )
    updates = {
        "TC_E1_01_02_via00": 0.6,
        "TC_E1_01_03_via00": 0.6,
        "TC_E1_01_02_via04": 0.2,
        "TC_E1_01_03_via04": 0.2,
    }

    normalize_tc_updates(updates, mfa)

    for via in ("via00", "via04"):
        row = [v for k, v in updates.items() if k.endswith(via)]
        assert len(row) == 2
        assert abs(sum(row) - 1.0) < 1e-9, (via, row)
        for v in row:
            assert abs(v - 0.5) < 1e-9, (via, row)


def test_mc_normalisation_leaves_aggregate_processes_alone():
    """The ordinary path must be untouched by the extra key field."""
    from engine.mc_simulation import normalize_tc_updates

    mfa = _FakeSystem(
        flows=[
            _FakeFlow("F_00_01", 0, 1),
            _FakeFlow("F_01_02", 1, 2),
            _FakeFlow("F_01_03", 1, 3),
        ]
    )
    updates = {"TC_E1_01_02": 0.6, "TC_E1_01_03": 0.6}

    normalize_tc_updates(updates, mfa)

    assert abs(sum(updates.values()) - 1.0) < 1e-9
    assert all(abs(v - 0.5) < 1e-9 for v in updates.values())


class _FakeFlow:
    """Minimal stand-in: normalize_tc_updates only reads Name/P_Start/P_End."""

    def __init__(self, name, start, end):
        self.Name = name
        self.P_Start = start
        self.P_End = end


class _FakeSystem:
    def __init__(self, flows):
        self.FlowDict = {f.Name: f for f in flows}


# ── Plumbing ─────────────────────────────────────────────────────────────────


def test_flow_tc_map_keeps_aggregate_lookups_intact():
    """Tuple keys must not disturb ``flow_tc_map.get(flow_id)``.

    Every existing consumer (solver, dsm_model) looks a flow up by name. A
    ``str`` key cannot collide with a ``(str, int)`` key, which is the whole
    reason the input-specific rows were added to the same dict rather than
    threaded through as a second map.
    """
    parts = golden_utils.build_case_study_yaml(
        _config("T02e_Splitter_InputSpecific_Routing")
    )
    flow_tc_map = parts["flow_tc_map"]

    via_keys = [k for k in flow_tc_map if isinstance(k, tuple)]
    assert via_keys, "expected input-specific rows to be keyed by (flow, via)"

    # P1's outflows are input-specific only, so they have no aggregate entry...
    assert flow_tc_map.get("F_01_02") is None
    # ...while the per-inflow rows resolve, and name distinct parameters.
    row_a = flow_tc_map[("F_01_02", 0)]
    row_b = flow_tc_map[("F_01_02", 4)]
    assert row_a["material"] != row_b["material"]
    assert row_a["material"].endswith("_via00")
    assert row_b["material"].endswith("_via04")


def test_parameter_export_handles_mixed_keys():
    """The one place that *iterates* flow_tc_map must survive tuple keys."""
    from reporting import parameter_export

    reverse = parameter_export._reverse_flow_tc_map(
        {
            "F_01_02": {"material": "TC_E1_01_02"},
            ("F_01_02", 4): {"material": "TC_E1_01_02_via04"},
        }
    )
    assert reverse["TC_E1_01_02"] == ("F_01_02", "material", None)
    assert reverse["TC_E1_01_02_via04"] == ("F_01_02", "material", 4)


# ── Consistency checker ──────────────────────────────────────────────────────


def _load(name):
    from systemdefiner import storage

    return storage.load_case_study(name)


def _check(cfg):
    from systemdefiner.consistency import check_config_consistency

    return check_config_consistency(cfg)


@pytest.mark.parametrize(
    "name",
    [
        "T02_Splitting_a_flow",
        "T02b_Splitter_InputSpecific_SingleInflow",
        "T02c_Splitter_InputSpecific_MultiInflow",
        "T02d_Splitter_MultiInflow_Aggregate",
        "T02e_Splitter_InputSpecific_Routing",
        "T03_Transforming_a_Flow",
        "T03b_Transformer_InputSpecific",
    ],
)
def test_fixtures_are_consistent(name):
    """Every fixture must pass the checker cleanly.

    Guards the false-positive direction specifically: the duplicate-TC check
    keys on (process, flow), which an input-specific process legitimately
    repeats once per inflow, and the sum-to-1 check totals a process's rows,
    which for a matrix is n_inflows rather than 1. Both would turn a valid model
    red in the editor.
    """
    assert _check(_load(name)) == []


def test_row_that_does_not_sum_to_one_is_reported_even_if_the_matrix_does():
    """The invariant is per inflow row, so a compensating pair must not hide.

    Rows of 0.5/0.5 and 0.1/0.9 both sum to 1 and are fine; rows of 0.5/0.4 and
    0.6/0.5 are each broken while the matrix still totals 2.0 — i.e. exactly
    what a process-wide check would wave through after dividing by the inflow
    count.
    """
    cfg = _load("T02e_Splitter_InputSpecific_Routing")
    by_key = {(tc.flow_id, tc.inflow_id): tc for tc in cfg.transfer_coefficients}
    by_key[("F_01_02", "F_00_01")].values["material"] = 0.5
    by_key[("F_01_03", "F_00_01")].values["material"] = 0.4  # row sums to 0.9
    by_key[("F_01_02", "F_04_01")].values["material"] = 0.6
    by_key[("F_01_03", "F_04_01")].values["material"] = 0.5  # row sums to 1.1

    messages = [i["message"] for i in _check(cfg)]
    assert any("0.9000" in m and "F_00_01" in m for m in messages), messages
    assert any("1.1000" in m and "F_04_01" in m for m in messages), messages


def test_uncovered_inflow_is_reported():
    """An inflow with no row and no aggregate fallback is an error, not a warning."""
    cfg = _load("T02e_Splitter_InputSpecific_Routing")
    cfg.transfer_coefficients = [
        tc for tc in cfg.transfer_coefficients if tc.inflow_id != "F_04_01"
    ]

    issues = _check(cfg)
    assert any(
        i["level"] == "error" and "F_04_01" in i["message"] and "lost" in i["message"]
        for i in issues
    ), issues


def test_true_duplicate_row_is_still_caught():
    """Widening the key must not stop it catching a genuine duplicate."""
    cfg = _load("T02e_Splitter_InputSpecific_Routing")
    cfg.transfer_coefficients.append(
        cfg.transfer_coefficients[0].model_copy(deep=True)
    )

    messages = [i["message"] for i in _check(cfg)]
    assert any("Duplicate TC entry" in m for m in messages), messages


# ── SystemDefiner exposure ───────────────────────────────────────────────────


def _logic_options(client, url):
    """Return [(value, is_selected)] from a page's logic <select>."""
    import re

    html = client.get(url).text
    i = html.find('name="logic"')
    assert i >= 0, f"no logic select on {url}"
    segment = html[i : html.find("</select>", i)]
    return [
        (v, "selected" in attrs)
        for v, attrs in re.findall(r'<option value="([^"]+)"\s*([^>]*)>', segment)
    ]


@pytest.fixture
def client():
    from starlette.testclient import TestClient

    from systemdefiner.main import app

    with TestClient(app, raise_server_exceptions=True) as c:
        yield c


def test_new_process_form_withholds_input_specific_logics(client):
    """Until the TC editor renders a matrix, these must not be creatable.

    A process created with an input-specific logic through the GUI would get a
    TC page showing one aggregate column, so its per-inflow rows could not be
    entered and it would route nothing.
    """
    offered = [v for v, _ in _logic_options(client, "/T02_Splitting_a_flow/processes")]
    assert "Splitter_InputSpecific" not in offered
    assert "Transformer_InputSpecific" not in offered
    assert "Splitter" in offered  # the ordinary ones are untouched


def test_edit_form_still_offers_the_logic_a_process_already_has(client):
    """Withholding a logic from the create menu must not rewrite existing ones.

    A <select> whose options omit the current value renders with nothing
    selected, so the browser shows the first option — "Input". Opening the page
    to rename the process and saving would then silently turn a
    Splitter_InputSpecific into an Input, destroying the model. The current
    value is therefore always offered on the edit form.
    """
    options = _logic_options(
        client, "/T02e_Splitter_InputSpecific_Routing/processes/1/edit"
    )
    offered = [v for v, _ in options]
    selected = [v for v, is_sel in options if is_sel]

    assert "Splitter_InputSpecific" in offered
    assert selected == ["Splitter_InputSpecific"], (
        "exactly one option must be preselected, and it must be the current "
        "logic — otherwise a plain save rewrites it"
    )


def test_edit_form_does_not_leak_the_logic_onto_ordinary_processes(client):
    """The exception is scoped to the process that actually has the logic."""
    options = _logic_options(
        client, "/T02e_Splitter_InputSpecific_Routing/processes/0/edit"
    )
    offered = [v for v, _ in options]
    assert "Splitter_InputSpecific" not in offered
    assert [v for v, is_sel in options if is_sel] == ["Input"]


def test_tc_overview_lists_input_specific_as_editable(client):
    """A static input-specific process is a normal, editable entry.

    It also must never trip the page's empty state, which used to fire when the
    process list came back empty and claimed "No processes with outgoing flows
    found" -- false for T02e, whose P1 has two.
    """
    html = client.get("/T02e_Splitter_InputSpecific_Routing/tcs").text

    assert "No processes with outgoing flows found" not in html
    assert "cannot be edited here" not in html
    assert ">Edit TCs<" in html
    assert "Splitter_InputSpecific" in html


def test_tc_overview_unchanged_for_an_ordinary_splitter(client):
    html = client.get("/T02_Splitting_a_flow/tcs").text
    assert ">Edit TCs<" in html
    assert "cannot be edited here" not in html
    assert "No processes with outgoing flows found" not in html


def test_tc_overview_empty_state_survives_for_a_study_with_no_tc_processes(client):
    """The original message must still be said where it is true.

    T01 is Input -> Output with no TC-driven process at all.
    """
    html = client.get("/T01_First_MFA/tcs").text
    assert "No processes with outgoing flows found" in html


def test_tc_overview_flags_the_dynamic_matrix_case():
    """Dynamic input-specific is the one combination still not editable here."""
    import shutil

    from starlette.testclient import TestClient

    from systemdefiner.main import app

    probe = "ZZ_test_overview_dynamic"
    dst = _probe_study("T02e_Splitter_InputSpecific_Routing", probe)
    try:
        cfg_path = os.path.join(dst, "config.yaml")
        text = open(cfg_path, encoding="utf-8").read()
        open(cfg_path, "w", encoding="utf-8").write(
            text.replace("tc_config: Static", "tc_config: Dynamic", 1)
        )
        with TestClient(app, raise_server_exceptions=True) as c:
            html = c.get("/" + probe + "/tcs").text
        assert "cannot be edited here" in html
        # The completeness figure is the one thing not checkable in the editor.
        assert "4 of 4" in html
        assert "No processes with outgoing flows found" not in html
    finally:
        shutil.rmtree(os.path.join(CASE_STUDIES, probe), ignore_errors=True)


# -- The matrix editor --------------------------------------------------------


def _probe_study(src_name, probe_name):
    """Copy a fixture to a scratch study so a save cannot damage the original."""
    import shutil

    src = os.path.join(CASE_STUDIES, src_name)
    dst = os.path.join(CASE_STUDIES, probe_name)
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(src, dst)
    cfg_path = os.path.join(dst, "config.yaml")
    text = open(cfg_path, encoding="utf-8").read()
    # The fixture ships read-only; the scratch copy must accept saves.
    open(cfg_path, "w", encoding="utf-8").write(
        text.replace("name: " + src_name, "name: " + probe_name, 1)
        .replace("\nreadonly: true", "\nreadonly: false", 1)
    )
    return dst


def _matrix(probe_name, pid=1):
    from systemdefiner import storage

    cfg = storage.load_case_study(probe_name)
    return sorted(
        (tc.inflow_id, tc.flow_id, tc.values.get("material"))
        for tc in cfg.transfer_coefficients
        if tc.process_id == pid
    )


def _payload(rows):
    """rows: {(outflow, via_pid): material}. Non-material elements zeroed."""
    data = {
        "tc_%s__via%s__%s" % (fid, via, elem): "0"
        for (fid, via) in rows
        for elem in ("WC", "DM", "TC")
    }
    data.update(
        {
            "tc_%s__via%s__material" % (fid, via): str(v)
            for (fid, via), v in rows.items()
        }
    )
    return data


def test_matrix_editor_renders_one_block_per_inflow(client):
    """The editor shows the inflow dimension the engine actually uses.

    Two inflows x two outflows x four elements = 16 fields, named so the inflow
    is part of the identity. Field names are generated and read back by the same
    helper and never parsed, which is what keeps this immune to the row-index
    bug class (see memory/systemdefiner_index_gap_bug.md).
    """
    import re

    html = client.get("/T02e_Splitter_InputSpecific_Routing/tcs/1").text
    fields = set(re.findall(r'name="(tc_[^"]+)"', html))

    assert len(fields) == 16, sorted(fields)
    assert "tc_F_01_02__via0__material" in fields
    assert "tc_F_01_02__via4__material" in fields
    headers = re.findall(r"<strong>Inflow ([^<]+)</strong>", html)
    assert headers == ["P0 \u2192 F_00_01", "P4 \u2192 F_04_01"], headers


def test_matrix_editor_round_trips_a_save():
    """A save through the GUI reaches the engine with the inflows intact."""
    import shutil

    from starlette.testclient import TestClient

    from systemdefiner.main import app

    probe = "ZZ_test_matrix_roundtrip"
    _probe_study("T02e_Splitter_InputSpecific_Routing", probe)
    try:
        with TestClient(app, raise_server_exceptions=True) as c:
            r = c.post(
                "/" + probe + "/tcs/1",
                data=_payload(
                    {
                        ("F_01_02", 0): 0.3,
                        ("F_01_03", 0): 0.7,
                        ("F_01_02", 4): 0.6,
                        ("F_01_03", 4): 0.4,
                    }
                ),
                follow_redirects=False,
            )
        assert r.status_code == 303, r.text[:400]
        assert _matrix(probe) == [
            ("F_00_01", "F_01_02", 0.3),
            ("F_00_01", "F_01_03", 0.7),
            ("F_04_01", "F_01_02", 0.6),
            ("F_04_01", "F_01_03", 0.4),
        ]

        # ...and the engine routes by the edited values: inflows are 100 and 60.
        arrays = _solve(probe)
        np.testing.assert_allclose(
            _flow(arrays, "F_01_02")[:, 0], 100 * 0.3 + 60 * 0.6, rtol=1e-12
        )
        np.testing.assert_allclose(
            _flow(arrays, "F_01_03")[:, 0], 100 * 0.7 + 60 * 0.4, rtol=1e-12
        )
    finally:
        shutil.rmtree(os.path.join(CASE_STUDIES, probe), ignore_errors=True)


def test_matrix_editor_validates_each_inflow_row_separately():
    """A compensating pair must not pass, and nothing is written when it fails.

    Rows of 0.9 and 1.1 total 2.0, which is exactly what a process-wide check
    would accept for a two-inflow process. Both rows are wrong; both must be
    reported, and the stored matrix must be untouched.
    """
    import re
    import shutil

    from starlette.testclient import TestClient

    from systemdefiner.main import app

    probe = "ZZ_test_matrix_rowsum"
    _probe_study("T02e_Splitter_InputSpecific_Routing", probe)
    try:
        before = _matrix(probe)
        with TestClient(app, raise_server_exceptions=True) as c:
            r = c.post(
                "/" + probe + "/tcs/1",
                data=_payload(
                    {
                        ("F_01_02", 0): 0.5,
                        ("F_01_03", 0): 0.4,
                        ("F_01_02", 4): 0.6,
                        ("F_01_03", 4): 0.5,
                    }
                ),
                follow_redirects=False,
            )
        assert r.status_code == 422
        errors = re.findall(r"<li>([^<]+)</li>", r.text)
        assert any("F_00_01" in e and "0.9000" in e for e in errors), errors
        assert any("F_04_01" in e and "1.1000" in e for e in errors), errors
        assert _matrix(probe) == before, "a rejected save must write nothing"
    finally:
        shutil.rmtree(os.path.join(CASE_STUDIES, probe), ignore_errors=True)


def test_ordinary_editor_field_names_are_unchanged(client):
    """The single-group path must stay byte-compatible with the old editor."""
    html = client.get("/T02_Splitting_a_flow/tcs/1").text
    assert 'name="tc_F_01_02_material"' in html
    assert "__via" not in html
    # The per-inflow block header; "Inflow" alone also occurs in the logic
    # glossary embedded in every page (Transformer_InflowCompositionBased).
    assert "<strong>Inflow " not in html


def test_ordinary_editor_still_saves():
    """One group is a matrix with a single row -- it must behave as before."""
    import shutil

    from starlette.testclient import TestClient

    from systemdefiner.main import app

    probe = "ZZ_test_ordinary_save"
    _probe_study("T02_Splitting_a_flow", probe)
    try:
        data = {
            "tc_%s_%s" % (fid, elem): "0"
            for fid in ("F_01_02", "F_01_03")
            for elem in ("WC", "DM", "TC")
        }
        data.update({"tc_F_01_02_material": "0.25", "tc_F_01_03_material": "0.75"})
        with TestClient(app, raise_server_exceptions=True) as c:
            r = c.post("/" + probe + "/tcs/1", data=data, follow_redirects=False)
        assert r.status_code == 303, r.text[:400]
        assert _matrix(probe) == [
            ("", "F_01_02", 0.25),
            ("", "F_01_03", 0.75),
        ], "an ordinary process must still store aggregate rows (blank inflow_id)"
    finally:
        shutil.rmtree(os.path.join(CASE_STUDIES, probe), ignore_errors=True)


def test_dynamic_matrix_is_still_refused():
    """The dynamic editor is positionally indexed, so it stays gated."""
    import shutil

    from starlette.testclient import TestClient

    from systemdefiner.main import app

    probe = "ZZ_test_dynamic_matrix"
    dst = _probe_study("T02e_Splitter_InputSpecific_Routing", probe)
    try:
        cfg_path = os.path.join(dst, "config.yaml")
        text = open(cfg_path, encoding="utf-8").read()
        open(cfg_path, "w", encoding="utf-8").write(
            text.replace("tc_config: Static", "tc_config: Dynamic", 1)
        )
        with TestClient(app, raise_server_exceptions=True) as c:
            g = c.get("/" + probe + "/tcs/1", follow_redirects=False)
            post = c.post("/" + probe + "/tcs/1", data={"x": "1"}, follow_redirects=False)
        assert g.status_code == 303
        assert post.status_code == 409
    finally:
        shutil.rmtree(os.path.join(CASE_STUDIES, probe), ignore_errors=True)


# ── The tutorial ─────────────────────────────────────────────────────────────


def test_t31_tutorial_numbers_are_the_ones_it_claims():
    """T31's prose quotes exact figures; pin them against the solver.

    The golden .npz pins the whole result, but it cannot catch the tutorial's
    *description* drifting from what the model does -- a reader following the
    arithmetic is the point of a tutorial.

    Mill A: 100 Mg at 50/50.  Mill B: 60 Mg at 25/75.
        panels = 100*0.50 + 60*0.25 = 65
        energy = 100*0.50 + 60*0.75 = 95
    """
    arrays = _solve("T31_Input_Specific_TCs")
    mat, wc = 0, 1

    panels = _flow(arrays, "F_02_03")
    energy = _flow(arrays, "F_02_04")

    np.testing.assert_allclose(panels[:, mat], 65.0, rtol=1e-12)
    np.testing.assert_allclose(energy[:, mat], 95.0, rtol=1e-12)

    # Composition follows each mill's own stream: A is 50 % water, B is 20 %.
    np.testing.assert_allclose(
        panels[:, wc], 100 * 0.50 * 0.5 + 60 * 0.25 * 0.2, rtol=1e-12
    )

    inflow = _flow(arrays, "F_00_02")[:, mat] + _flow(arrays, "F_01_02")[:, mat]
    np.testing.assert_allclose(panels[:, mat] + energy[:, mat], inflow, rtol=1e-12)


def test_t31_is_not_expressible_as_a_plain_splitter():
    """The tutorial's claim that this needs the new logic must actually hold.

    A plain Splitter blends first, so it routes the same fraction of both mills'
    chips. If some single coefficient reproduced T31's outflows, the tutorial
    would be teaching a distinction that does not exist.
    """
    arrays = _solve("T31_Input_Specific_TCs")
    mat = 0
    total_in = 160.0
    panels = arrays["flow/F_02_03"][0, mat]

    blended = panels / total_in  # 0.40625
    # Under one blended coefficient each mill contributes pro rata...
    from_a = 100.0 * blended
    from_b = 60.0 * blended
    # ...which is not what the model does (50 and 15).
    assert abs(from_a - 100.0 * 0.50) > 1.0
    assert abs(from_b - 60.0 * 0.25) > 1.0
