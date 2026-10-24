"""Dashboard support code: output folders, run manifest, study picker, recent list."""
from __future__ import annotations

import os

import config
import pandas as pd
import study_catalog
import yaml
from reporting.run_manifest import build_run_manifest, file_sha256, write_run_manifest

# ── Output folders ────────────────────────────────────────────────────────────

def test_study_label_from_case_study_and_excel():
    assert config.study_label("01_data/01_input/case_studies/T06_X/config.yaml") == "T06_X"
    assert config.study_label(os.path.join("data", "my_model.xlsm")) == "my_model"
    assert config.study_label(None) == "study"


def test_output_dir_is_per_study():
    a = config.output_dir("A", "results")
    b = config.output_dir("B", "results")
    assert a != b
    assert a == os.path.join("01_data", "02_output", "A", "results")
    assert config.output_dir("A") == os.path.join("01_data", "02_output", "A")


# ── Manifest ──────────────────────────────────────────────────────────────────

class _Cfg:
    Start_Year, End_Year, MC_SEED, MC_ITERATIONS = 2025, 2125, 42, 100


def test_manifest_records_input_fingerprint_and_mc(tmp_path):
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text("name: x\n", encoding="utf-8")
    mc = pd.DataFrame({"S_1_material": [1.0, 2.0, 3.0]})
    mc.attrs["mc_summary"] = {"seed": 42, "n_iterations": 3, "n_failed": 0}
    m = build_run_manifest(study="x", input_file=str(cfg_file), config_obj=_Cfg(),
                           solver_info={"converged": True, "iterations": 4},
                           scenarios=["A"], mc_results=mc, files=["results/a.xlsx"])
    assert m["input_sha256"] == file_sha256(str(cfg_file))
    assert m["monte_carlo"] == {"seed": 42, "iterations_requested": 3,
                                "iterations_completed": 3, "failed": 0}
    assert m["solver"] == {"converged": True, "iterations": 4}
    path = write_run_manifest(str(tmp_path / "out"), m)
    assert yaml.safe_load(open(path, encoding="utf-8"))["study"] == "x"


def test_manifest_without_mc(tmp_path):
    m = build_run_manifest(study="x", input_file=None)
    assert m["monte_carlo"] is None and m["input_sha256"] is None


def test_sha_ignores_line_endings(tmp_path):
    a, b = tmp_path / "a.yaml", tmp_path / "b.yaml"
    a.write_bytes(b"x: 1\ny: 2\n")
    b.write_bytes(b"x: 1\r\ny: 2\r\n")
    assert file_sha256(str(a)) == file_sha256(str(b))


# ── Picker and recent list ────────────────────────────────────────────────────

def test_picker_groups_tutorials_by_topic_and_ends_with_other():
    opts = study_catalog.picker_options()
    labels = [lbl for lbl, _ in opts]
    values = [v for _, v in opts]
    assert values[-1] == study_catalog.OTHER
    assert any("Tutorials · Getting started" in lbl for lbl in labels)
    t01 = next(lbl for lbl, v in opts if v == "T01_First_MFA")
    assert t01.startswith("T01 · ")


def test_picker_puts_recent_first():
    opts = study_catalog.picker_options(recent=["T06_First_Order_Decay", "gone"])
    assert opts[0] == ("──  Recently used  ──", None)
    assert opts[1][1] == "T06_First_Order_Decay"
    assert "gone" not in [v for _, v in opts]


def test_recent_list_moves_to_front_and_caps(tmp_path):
    f = tmp_path / "recent.json"
    for n in "abcdefg":
        study_catalog.remember(n, f)
    study_catalog.remember("c", f)
    got = study_catalog.read_recent(f)
    assert got[0] == "c" and len(got) == study_catalog.RECENT_MAX


def test_recent_list_survives_a_broken_file(tmp_path):
    f = tmp_path / "recent.json"
    f.write_text("{not json", encoding="utf-8")
    assert study_catalog.read_recent(f) == []


def test_name_from_path():
    assert study_catalog.name_from_path("01_data/01_input/case_studies/T06/config.yaml") == "T06"
    assert study_catalog.name_from_path("model.xlsm") is None


def test_output_file_creates_its_folder(tmp_path):
    p = config.output_file("S", "mc", "mc_results.xlsx", root=str(tmp_path))
    assert os.path.isdir(os.path.dirname(p))
    assert p.endswith(os.path.join("S", "mc", "mc_results.xlsx"))


def test_sha_of_binary_input_is_byte_exact(tmp_path):
    import hashlib

    payload = bytes([0x50, 0x4B, 0x03, 0x04, 0x0D, 0x0A, 0x00])   # zip header with CRLF and NUL
    x = tmp_path / "model.xlsm"
    x.write_bytes(payload)
    assert file_sha256(str(x)) == hashlib.sha256(payload).hexdigest()


# ── Excel input deprecation (v1.6.0, removal in v1.7.0) ──────────────────────

_TEMPLATE = os.path.join("01_data", "01_input", "template",
                         "260503_bioDYM_Systemmanager_template_final.xlsm")


def test_excel_input_warns_visibly(capsys):
    import pytest

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with pytest.warns(FutureWarning, match="v1.7.0"):
        config.load_configuration(os.path.join(root, _TEMPLATE))
    assert "deprecated" in capsys.readouterr().out


def test_no_excel_path_does_not_warn(recwarn):
    config.load_configuration(None)
    assert not [w for w in recwarn if issubclass(w.category, FutureWarning)]
