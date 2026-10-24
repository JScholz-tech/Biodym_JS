"""Export, diagram, and Excel/YAML import routes.

Moved verbatim from ``main.py``.
"""
from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import quote
from typing import Optional

from fastapi import APIRouter, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse

from systemdefiner import storage
from systemdefiner.cascades import _purge_flow_references
from systemdefiner.deps import _ctx, templates
from systemdefiner.forms import (
    _apply_extra_yaml,
    _parse_bom_from_yaml,
    _parse_tcs_from_yaml,
)
from systemdefiner.models.config_schema import (
    CaseStudyConfig,
    DsmParams,
    Flow,
    FlowCapParams,
    FompParams,
    LfgParams,
    Process,
    ProcessLogic,
    StockConfig,
    TCConfig,
)

router = APIRouter()


def _duplicate_id_errors(cfg) -> list[str]:
    """Duplicate process IDs / flow IDs / element names in an imported config —
    downstream sheets key on these, so duplicates silently collide (last or
    first wins depending on the consumer)."""
    msgs: list[str] = []
    seen: set = set()
    for p in cfg.processes:
        if p.id in seen:
            msgs.append(f"duplicate process ID P{p.id}")
        seen.add(p.id)
    seen = set()
    for f in cfg.flows:
        if f.id in seen:
            msgs.append(f"duplicate flow ID '{f.id}'")
        seen.add(f.id)
    seen = set()
    for e in cfg.model.elements:
        if e in seen:
            msgs.append(f"duplicate constituent name '{e}'")
        seen.add(e)
    return msgs


def _purge_stale_refs_after_import(cfg) -> None:
    """After a partial (Excel) import replaced processes/flows, drop preserved
    entries that now point at flows or processes that no longer exist —
    otherwise dangling TCs export junk ``TC_E*_00_00`` parameters."""
    valid_fids = {f.id for f in cfg.flows}
    stale_fids = set()
    for tc in cfg.transfer_coefficients:
        if tc.flow_id not in valid_fids:
            stale_fids.add(tc.flow_id)
    for fc in cfg.flow_compositions:
        if fc.flow_id not in valid_fids:
            stale_fids.add(fc.flow_id)
    for fd in cfg.flow_data:
        if fd.flow_id not in valid_fids:
            stale_fids.add(fd.flow_id)
    for e in cfg.bom_assembly:
        for bf in e.flows:
            if bf.flow_id not in valid_fids:
                stale_fids.add(bf.flow_id)
    _purge_flow_references(cfg, stale_fids)
    valid_pids = {p.id for p in cfg.processes}
    cfg.transfer_coefficients = [
        tc for tc in cfg.transfer_coefficients if tc.process_id in valid_pids
    ]
    cfg.bom_assembly = [e for e in cfg.bom_assembly if e.process_id in valid_pids]
    cfg.initial_stocks = [s for s in cfg.initial_stocks if s.process_id in valid_pids]


@router.get("/{name}/export")
async def export_yaml(name: str):
    from systemdefiner.storage import _config_path

    path = _config_path(name)
    return FileResponse(
        path, media_type="application/x-yaml", filename=f"{name}_config.yaml"
    )


def dashboard_url() -> str:
    """Base URL of the Voila dashboard; ``uv run biodym`` sets the real port."""
    return os.environ.get("BIODYM_DASHBOARD_URL", "http://127.0.0.1:8866").rstrip("/")


def _listening(url: str) -> bool:
    """TCP check only: an HTTP GET on Voila's root would execute the notebook."""
    import socket
    from urllib.parse import urlsplit

    parts = urlsplit(url)
    try:
        with socket.create_connection((parts.hostname, parts.port or 80), timeout=1.0):
            return True
    except OSError:
        return False


@router.get("/{name}/open-dashboard")
async def open_dashboard(request: Request, name: str):
    """Hand the study to the dashboard, or say how to start it.

    The dashboard reads ``?study=`` and preselects the study; it never starts
    a calculation on its own. Checked first so the user does not land on a
    dead browser tab when the dashboard is not running.
    """
    cfg = storage.load_case_study(name)
    url = dashboard_url()
    if _listening(url):
        return RedirectResponse(f"{url}/?study={quote(name, safe='')}", status_code=303)
    return templates.TemplateResponse(
        request,
        "dashboard_offline.html",
        _ctx(cfg=cfg, dashboard_url=url),
        status_code=503,
    )


# ── Model diagram (user-uploaded image shown in the page header) ────────────
@router.get("/{name}/diagram")
async def get_diagram(name: str):
    path = storage.diagram_path(name)
    if not path:
        raise HTTPException(404, "No diagram uploaded")
    return FileResponse(path)


@router.post("/{name}/diagram")
async def upload_diagram(request: Request, name: str, file: UploadFile):
    if not storage.case_study_exists(name):
        raise HTTPException(404)
    contents = await file.read()
    try:
        storage.save_diagram(name, file.filename or "", contents)
    except ValueError as exc:
        return templates.TemplateResponse(
            request,
            "error.html",
            {"code": 422, "message": str(exc)},
            status_code=422,
        )
    return RedirectResponse(f"/{name}/general?saved=1", status_code=303)


@router.post("/{name}/diagram/delete")
async def remove_diagram(name: str):
    storage.delete_diagram(name)
    return RedirectResponse(f"/{name}/general?saved=1", status_code=303)


@router.get("/{name}/import")
async def import_form(request: Request, name: str):
    cfg = storage.load_case_study(name)
    return templates.TemplateResponse(request, "import.html", _ctx(cfg=cfg))


@router.post("/{name}/import")
async def import_excel(request: Request, name: str, file: UploadFile):
    import tempfile

    import pandas as pd

    cfg = storage.load_case_study(name)
    suffix = Path(file.filename or "upload.xlsx").suffix.lower()

    # ── YAML import: load directly into CaseStudyConfig ──────────────────────
    if suffix in (".yaml", ".yml"):
        try:
            import yaml as _yaml

            contents = await file.read()
            raw = _yaml.safe_load(contents.decode("utf-8")) or {}
            raw.setdefault("name", name)
            imported = CaseStudyConfig.model_validate(raw)
            # Keep the current case study name; everything else is replaced
            imported.name = name
            if dups := _duplicate_id_errors(imported):
                return templates.TemplateResponse(
                    request,
                    "import.html",
                    _ctx(cfg=cfg, error=f"YAML import failed: {'; '.join(dups)}."),
                    status_code=422,
                )
            storage.save_case_study(imported)
        except Exception as exc:
            return templates.TemplateResponse(
                request,
                "import.html",
                _ctx(cfg=cfg, error=f"YAML import failed: {exc}"),
                status_code=422,
            )
        return RedirectResponse(f"/{name}", status_code=303)

    # ── Excel import ──────────────────────────────────────────────────────────
    from systemdefiner.yaml_schema import model_to_yaml

    tmp_path: Optional[str] = None
    try:
        contents = await file.read()
        with tempfile.NamedTemporaryFile(suffix=suffix or ".xlsx", delete=False) as tmp:
            tmp.write(contents)
            tmp_path = tmp.name

        sheets = pd.read_excel(tmp_path, sheet_name=None, header=0, engine="openpyxl")
        yaml_data = model_to_yaml(sheets, source_file=file.filename)
    except Exception as exc:
        if tmp_path:
            Path(tmp_path).unlink(missing_ok=True)
        return templates.TemplateResponse(
            request,
            "import.html",
            _ctx(cfg=cfg, error=f"Import failed: {exc}"),
            status_code=422,
        )
    finally:
        if tmp_path:
            Path(tmp_path).unlink(missing_ok=True)

    _valid_logics = {e.value for e in ProcessLogic}
    _valid_stocks = {e.value for e in StockConfig}
    _valid_tcs = {e.value for e in TCConfig}

    if "model" in yaml_data:
        m = yaml_data["model"]
        cfg.model.start_year = m.get("start_year", cfg.model.start_year)
        cfg.model.end_year = m.get("end_year", cfg.model.end_year)
        if "elements" in m:
            cfg.model.elements = m["elements"]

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

    imported_tcs = _parse_tcs_from_yaml(yaml_data.get("transfer_coefficients", []))
    imported_keys = {(tc.process_id, tc.flow_id) for tc in imported_tcs}
    # Preserve existing TCs for any (process, flow) pair not covered by the import.
    preserved = [
        tc for tc in cfg.transfer_coefficients
        if (tc.process_id, tc.flow_id) not in imported_keys
    ]
    cfg.transfer_coefficients = preserved + imported_tcs
    # Replace BOM entries only when the workbook actually carries the BOM sheet
    # (model_to_yaml always emits the key, so key presence can't distinguish
    # "no sheet" from "empty sheet") — importing a workbook without BOM data
    # must not wipe existing BOM config.
    if "3_3_Definition_BOM_Assembly" in sheets:
        cfg.bom_assembly = _parse_bom_from_yaml(yaml_data.get("bom_assembly", []))
    _apply_extra_yaml(yaml_data, cfg)

    if dups := _duplicate_id_errors(cfg):
        return templates.TemplateResponse(
            request,
            "import.html",
            _ctx(cfg=cfg, error=f"Import failed: {'; '.join(dups)}."),
            status_code=422,
        )
    # The import replaced processes/flows wholesale — drop preserved entries
    # that now dangle.
    _purge_stale_refs_after_import(cfg)

    storage.save_case_study(cfg)
    return RedirectResponse(f"/{name}?saved=1", status_code=303)
