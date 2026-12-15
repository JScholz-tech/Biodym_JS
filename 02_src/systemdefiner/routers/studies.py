"""Case-study lifecycle routes: list, create (blank / from Excel), delete,
clone, overview, settings. Moved verbatim from ``main.py``.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse
from systemdefiner import storage
from systemdefiner.deps import _ctx, templates
from systemdefiner.forms import (
    _apply_extra_yaml,
    _parse_bom_from_yaml,
    _parse_tcs_from_yaml,
    _slug,
)
from systemdefiner.health import (
    _DISPLAY_UNIT_OPTIONS,
    _PLOT_THEME_OPTIONS,
    _UOM_OPTIONS,
    _model_health,
)
from systemdefiner.models.config_schema import (
    MAX_SELECTED_SCENARIOS,
    CaseStudyConfig,
    DsmParams,
    Flow,
    FlowCapParams,
    FompParams,
    LfgParams,
    ModelSettings,
    Process,
    ProcessLogic,
    StockConfig,
    TCConfig,
)
from systemdefiner.overview import issues_by_section, section_rows

router = APIRouter()

@router.get("/")
async def index(request: Request):
    studies = storage.list_case_studies()
    return templates.TemplateResponse(request, "index.html", _ctx(studies=studies))


@router.get("/glossary")
async def glossary(request: Request):
    from systemdefiner import terms

    return templates.TemplateResponse(
        request, "glossary.html", _ctx(sections=terms.catalogue())
    )


async def _create_from_yaml(request: Request, slug: str, file: UploadFile):
    """New study from a study YAML: validated as a whole, saved under ``slug``."""
    import yaml as _yaml

    from systemdefiner.routers.io import _duplicate_id_errors

    try:
        raw = _yaml.safe_load((await file.read()).decode("utf-8")) or {}
        raw["name"] = slug
        cfg = CaseStudyConfig.model_validate(raw)
        if dups := _duplicate_id_errors(cfg):
            raise ValueError("; ".join(dups))
    except Exception as exc:
        studies = storage.list_case_studies()
        return templates.TemplateResponse(
            request,
            "index.html",
            _ctx(studies=studies, import_error=f"Import failed: {exc}"),
            status_code=422,
        )
    storage.save_case_study(cfg)
    return RedirectResponse(f"/{slug}", status_code=303)


@router.post("/create-from-excel")
async def create_from_excel(
    request: Request, name: str = Form(...), file: UploadFile = None
):
    """Create a new case study from a file in one step: a study YAML or an Excel file.

    YAML is the study format (validated as it is, under the new name). Excel
    is deprecated and removed in v1.7.0.
    """
    import tempfile

    import pandas as pd
    from systemdefiner.yaml_schema import model_to_yaml

    slug = _slug(name)
    if not slug:
        studies = storage.list_case_studies()
        return templates.TemplateResponse(
            request,
            "index.html",
            _ctx(studies=studies, import_error="Invalid name."),
            status_code=400,
        )
    if storage.case_study_exists(slug):
        studies = storage.list_case_studies()
        return templates.TemplateResponse(
            request,
            "index.html",
            _ctx(studies=studies, import_error=f"Case study '{slug}' already exists."),
            status_code=400,
        )

    if Path(file.filename or "").suffix.lower() in (".yaml", ".yml"):
        return await _create_from_yaml(request, slug, file)

    tmp_path: Optional[str] = None
    try:
        contents = await file.read()
        suffix = Path(file.filename or "upload.xlsx").suffix or ".xlsx"
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            tmp.write(contents)
            tmp_path = tmp.name

        sheets = pd.read_excel(tmp_path, sheet_name=None, header=0, engine="openpyxl")
        yaml_data = model_to_yaml(sheets, source_file=file.filename)
    except Exception as exc:
        if tmp_path:
            Path(tmp_path).unlink(missing_ok=True)
        studies = storage.list_case_studies()
        return templates.TemplateResponse(
            request,
            "index.html",
            _ctx(studies=studies, import_error=f"Import failed: {exc}"),
            status_code=422,
        )
    finally:
        if tmp_path:
            Path(tmp_path).unlink(missing_ok=True)

    m = yaml_data.get("model", {})
    cfg = CaseStudyConfig(
        name=slug,
        model=ModelSettings(
            start_year=m.get("start_year", 2025),
            end_year=m.get("end_year", 2125),
            elements=m.get("elements", ["material", "WC", "DM", "TC"]),
        ),
    )

    _valid_logics = {e.value for e in ProcessLogic}
    _valid_stocks = {e.value for e in StockConfig}
    _valid_tcs = {e.value for e in TCConfig}

    if yaml_data.get("processes"):

        def _proc_from_yaml(p: dict) -> Process:
            fomp_d = p.get("fomp")
            dsm_d = p.get("dsm")
            lfg_d = p.get("lfg")
            fc_d = p.get("flowcap")
            return Process(
                id=p["id"],
                name=p.get("name", ""),
                logic=ProcessLogic(p["logic"])
                if p.get("logic") in _valid_logics
                else ProcessLogic.splitter,
                stock=StockConfig(p["stock"])
                if p.get("stock") in _valid_stocks
                else StockConfig.no_stock,
                tc_config=TCConfig(p["tc_config"])
                if p.get("tc_config") in _valid_tcs
                else TCConfig.no_tc,
                fomp=FompParams(**fomp_d) if fomp_d else None,
                dsm=DsmParams(**dsm_d) if dsm_d else None,
                lfg=LfgParams(**lfg_d) if lfg_d else None,
                flowcap=FlowCapParams(**fc_d) if fc_d else None,
            )

        cfg.processes = [_proc_from_yaml(p) for p in yaml_data["processes"]]

    if yaml_data.get("flows"):
        cfg.flows = [
            Flow(
                id=str(f["id"]),
                name=f.get("name", str(f["id"])),
                from_process=f.get("from_process", 0),
                to_process=f.get("to_process", 0),
            )
            for f in yaml_data["flows"]
        ]

    cfg.transfer_coefficients = _parse_tcs_from_yaml(
        yaml_data.get("transfer_coefficients", [])
    )
    cfg.bom_assembly = _parse_bom_from_yaml(yaml_data.get("bom_assembly", []))
    _apply_extra_yaml(yaml_data, cfg)

    storage.save_case_study(cfg)
    return RedirectResponse(f"/{slug}", status_code=303)


def _refuse_tutorial_name(name: str) -> None:
    """T##_… names are tracked by git and pinned by the golden suite."""
    if storage._TUTORIAL_NAME_RE.match(name) and not storage.editing_unlocked():
        raise HTTPException(
            400,
            f"'{name}': names starting with T and two digits are reserved for "
            "tutorials. Choose another name, e.g. My_" + name + ".",
        )


@router.post("/new")
async def new_case_study(
    name: str = Form(...),
    start_year: int = Form(2025),
    end_year: int = Form(2125),
    elements: str = Form("material, WC, DM, TC"),
):
    slug = _slug(name)
    if not slug:
        raise HTTPException(400, "Invalid name")
    if storage.case_study_exists(slug):
        raise HTTPException(400, f"Case study '{slug}' already exists")
    _refuse_tutorial_name(slug)
    cfg = CaseStudyConfig(
        name=slug,
        model=ModelSettings(
            start_year=start_year,
            end_year=end_year,
            elements=[e.strip() for e in elements.split(",") if e.strip()],
        ),
    )
    storage.save_case_study(cfg)
    return RedirectResponse(f"/{slug}", status_code=303)


@router.post("/{name}/delete")
async def delete_case_study(name: str):
    storage.delete_case_study(name)
    return RedirectResponse("/", status_code=303)


@router.post("/{name}/clone")
async def clone_case_study(request: Request, name: str):
    form = await request.form()
    new_name = _slug((form.get("new_name") or "").strip())
    if not new_name:
        # Auto-name the copy (My_T06_… for tutorials, {name}_copy otherwise)
        # so the button works without any client-side input.
        new_name = storage.copy_name_for(name)
    try:
        _refuse_tutorial_name(new_name)
        storage.clone_case_study(name, new_name)
    except ValueError as exc:
        studies = storage.list_case_studies()
        return templates.TemplateResponse(
            request,
            "index.html",
            _ctx(studies=studies, import_error=str(exc)),
            status_code=400,
        )
    return RedirectResponse(f"/{new_name}", status_code=303)


@router.get("/{name}")
async def case_study_overview(request: Request, name: str):
    if not storage.case_study_exists(name):
        raise HTTPException(404, f"Case study '{name}' not found")
    cfg = storage.load_case_study(name)
    health = _model_health(cfg)
    return templates.TemplateResponse(
        request,
        "case_study.html",
        _ctx(cfg=cfg, health=health, rows=section_rows(cfg, health),
             general_issues=issues_by_section(health).get(None, [])),
    )


def _apply_general(form, cfg) -> None:
    """§1 General System Configuration fields (absent keys keep stored values)."""
    m = cfg.model
    cfg.description = form.get("description", cfg.description)
    m.start_year = _form_int(form, "start_year", m.start_year)
    m.end_year = _form_int(form, "end_year", m.end_year)
    m.unit_of_measurement = form.get(
        "unit_of_measurement", m.unit_of_measurement
    ).strip()
    m.sankey_title = form.get("sankey_title", m.sankey_title).strip()
    _apply_plot_settings(form, m)
    m.input_file = form.get("input_file", m.input_file).strip()
    m.output_file = form.get("output_file", m.output_file).strip()


def _apply_plot_settings(form, m) -> None:
    """Plot fields of §1 (absent keys keep stored values; blank years clear)."""
    if "plot_theme" in form:
        m.plot_theme = ModelSettings.normalize_plot_theme(form.get("plot_theme"))
    if "display_unit" in form:
        m.display_unit = ModelSettings.normalize_display_unit(form.get("display_unit"))
    if "reference_year" in form:
        raw = (form.get("reference_year") or "").strip()
        try:
            m.reference_year = int(raw) if raw else None
        except ValueError:
            pass  # keep the stored year rather than save garbage
    if "plot_x_from" in form or "plot_x_to" in form:
        lo = (form.get("plot_x_from") or "").strip()
        hi = (form.get("plot_x_to") or "").strip()
        if not lo and not hi:
            m.plot_x_range = []
        else:
            # One blank end means the study's own start or end year.
            m.plot_x_range = ModelSettings.check_x_range(
                [lo or m.start_year, hi or m.end_year])


def _apply_calculation(form, cfg) -> Optional[str]:
    """§2 Calculation Settings. Returns an error message instead of saving bad input.

    Checkboxes are absent when unticked, so this must only run for a form that
    actually renders them (the §2 page, or the legacy combined /settings form).
    """
    m = cfg.model

    def _bool(key):
        return key in form  # checkbox: present = True, absent = False

    def _tolerance(key, current, default):
        # Absent (older form) keeps the stored value, blank resets to the
        # default, anything not a finite number >= 0 keeps the stored value.
        if key not in form:
            return current
        raw = (form.get(key) or "").strip()
        if not raw:
            return default
        try:
            value = float(raw)
        except ValueError:
            return current
        return value if math.isfinite(value) and value >= 0 else current

    if "scenario_table" in form:
        # §2 page: one row per defined scenario, "Run" and "Paired MC" ticks,
        # addressed by position (scenario names may contain any character).
        chosen = [
            s.name for i, s in enumerate(cfg.scenarios) if f"run_{i}" in form
        ]
        if len(chosen) > MAX_SELECTED_SCENARIOS:
            return (
                f"{len(chosen)} scenarios are ticked to run; at most "
                f"{MAX_SELECTED_SCENARIOS} can be compared in one run."
            )
        for i, s in enumerate(cfg.scenarios):
            s.run_mc = f"mc_{i}" in form
        m.selected_scenarios = chosen
    else:
        # Legacy combined form: up to MAX_SELECTED_SCENARIOS name dropdowns.
        m.selected_scenarios = [
            (form.get(f"scenario_{i}", "") or "").strip()
            for i in range(MAX_SELECTED_SCENARIOS)
        ]

    m.run_dsm_calculation = _bool("run_dsm_calculation")
    m.run_fomp_calculation = _bool("run_fomp_calculation")
    if "lfg_switch_shown" in form:
        m.run_lfg_calculation = _bool("run_lfg_calculation")
    m.run_monte_carlo = _bool("run_monte_carlo")
    m.mc_iterations = _form_int(form, "mc_iterations", m.mc_iterations)
    m.mc_seed = (form.get("mc_seed", m.mc_seed) or "42").strip()
    m.mc_record_flows = _bool("mc_record_flows")
    m.solver_strict = _bool("solver_strict")
    m.solver_max_iterations = _form_int(
        form, "solver_max_iterations", m.solver_max_iterations
    )
    m.solver_rtol = _tolerance("solver_rtol", m.solver_rtol, 1e-5)
    m.solver_atol = _tolerance("solver_atol", m.solver_atol, 1e-8)
    m.run_scenario_analysis = _bool("run_scenario_analysis")
    return None


def _form_int(form, key, default):
    try:
        return int(form.get(key, default))
    except (ValueError, TypeError):
        return default


@router.post("/{name}/settings")
async def update_settings(request: Request, name: str):
    """Legacy combined form (§1 + §2 in one POST); kept for scripts and tests."""
    form = await request.form()
    cfg = storage.load_case_study(name)
    _apply_general(form, cfg)
    _apply_calculation(form, cfg)
    storage.save_case_study(cfg)
    return RedirectResponse(f"/{name}?saved=1", status_code=303)


@router.get("/{name}/general")
async def general_page(request: Request, name: str):
    cfg = storage.load_case_study(name)
    return templates.TemplateResponse(
        request, "general.html",
        _ctx(cfg=cfg, uom_options=_UOM_OPTIONS,
             plot_theme_options=_PLOT_THEME_OPTIONS,
             display_unit_options=_DISPLAY_UNIT_OPTIONS),
    )


@router.post("/{name}/general")
async def general_save(request: Request, name: str):
    form = await request.form()
    cfg = storage.load_case_study(name)
    _apply_general(form, cfg)
    storage.save_case_study(cfg)
    return RedirectResponse(f"/{name}/general?saved=1", status_code=303)


def _calculation_ctx(cfg, error: Optional[str] = None) -> dict:
    modules = [
        ("DSM", "Dynamic stock model: product lifetimes and cohorts",
         "run_dsm_calculation", (ProcessLogic.dsm, ProcessLogic.dsm_component)),
        ("FOMP", "First-order decay in a fast and a slow pool",
         "run_fomp_calculation", (ProcessLogic.fomp,)),
        ("LFG", "Landfill gas (UNFCCC multi-pool first-order decay)",
         "run_lfg_calculation", (ProcessLogic.lfg,)),
    ]
    rows = [
        {
            "label": label,
            "explain": explain,
            "field": field,
            "on": getattr(cfg.model, field),
            "users": [p for p in cfg.processes if p.logic in logics],
        }
        for label, explain, field, logics in modules
    ]
    return _ctx(cfg=cfg, modules=rows, max_scenarios=MAX_SELECTED_SCENARIOS,
                error=error)


@router.get("/{name}/calculation")
async def calculation_page(request: Request, name: str):
    cfg = storage.load_case_study(name)
    return templates.TemplateResponse(
        request, "calculation.html", _calculation_ctx(cfg)
    )


@router.post("/{name}/calculation")
async def calculation_save(request: Request, name: str):
    form = await request.form()
    cfg = storage.load_case_study(name)
    error = _apply_calculation(form, cfg)
    if error:
        return templates.TemplateResponse(
            request, "calculation.html",
            _calculation_ctx(storage.load_case_study(name), error=error),
            status_code=422,
        )
    storage.save_case_study(cfg)
    return RedirectResponse(f"/{name}/calculation?saved=1", status_code=303)


@router.post("/{name}/group")
async def set_group(request: Request, name: str):
    form = await request.form()
    cfg = storage.load_case_study(name)
    cfg.group = form.get("group", "").strip()
    storage.save_case_study(cfg)
    return RedirectResponse("/", status_code=303)
