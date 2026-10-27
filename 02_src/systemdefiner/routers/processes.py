"""Process routes: list, create, edit, delete, renumber.

Moved verbatim from ``main.py``.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse

from systemdefiner import storage
from systemdefiner.cascades import _compact_process_ids, _delete_process_cascade
from systemdefiner.consistency import input_substitution_residual_flow
from systemdefiner.deps import _ctx, templates
from systemdefiner.forms import (
    _parse_dsm,
    _parse_dsm_component,
    _parse_flowcap,
    _parse_fomp,
    _parse_input_substitution,
    _parse_lfg,
)
from systemdefiner.models.config_schema import (
    INPUT_SPECIFIC_LOGICS,
    Process,
    ProcessLogic,
    StockConfig,
    TCConfig,
)

router = APIRouter()

#: Logics offerable when creating a NEW process. All of them: the static TC
#: editor renders one block per inflow for the input-specific logics. Their
#: *dynamic* per-inflow TCs still have no editor, so those processes are created
#: and switched with static TCs (_tc_for).
_SELECTABLE_LOGICS = list(ProcessLogic)


def _tc_for(logic, tc_config, was_input_specific=False):
    """Static TCs for a process that becomes input-specific in the editor.

    A process that already was input-specific keeps its TC configuration, so a
    dynamic matrix authored in config.yaml is never rewritten by a save.
    """
    if logic in INPUT_SPECIFIC_LOGICS and not was_input_specific and tc_config == TCConfig.dynamic:
        return TCConfig.static
    return tc_config


def _logic_options_for(process):
    """Options for the EDIT form: the offerable set, plus what this process is.

    A `<select>` whose options do not include the current value renders with
    nothing selected, so the browser shows the first option — here "Input". The
    user opens the page to rename a process, saves, and its logic has silently
    become Input. Withholding a logic from the *creation* menu must never
    rewrite a process that already has it, so the current value is always
    offered, in enum order.
    """
    if process.logic in _SELECTABLE_LOGICS:
        return _SELECTABLE_LOGICS
    return [
        logic
        for logic in ProcessLogic
        if logic in _SELECTABLE_LOGICS or logic == process.logic
    ]


@router.get("/{name}/processes")
async def processes_list(request: Request, name: str):
    cfg = storage.load_case_study(name)
    ids = sorted(p.id for p in cfg.processes)
    has_id_gap = ids != list(range(len(ids)))
    return templates.TemplateResponse(
        request,
        "processes.html",
        _ctx(
            cfg=cfg,
            logic_options=_SELECTABLE_LOGICS,
            stock_options=list(StockConfig),
            tc_options=list(TCConfig),
            has_id_gap=has_id_gap,
        ),
    )


@router.post("/{name}/processes/new")
async def process_new(request: Request, name: str):
    form = await request.form()
    cfg = storage.load_case_study(name)

    # Process IDs are 0-based to match the BioDYM Excel convention (P0 is the
    # system boundary / Atmosphere). First process added gets id 0. Reuse the
    # lowest free id so a gap left by a deleted process gets filled instead of
    # leaving a permanent hole in the numbering.
    existing_ids = {p.id for p in cfg.processes}
    new_id = next(i for i in range(len(existing_ids) + 1) if i not in existing_ids)
    _valid_logic = {e.value for e in ProcessLogic}
    _valid_stock = {e.value for e in StockConfig}
    _valid_tc = {e.value for e in TCConfig}
    logic_raw = form.get("logic", ProcessLogic.splitter.value)
    logic = (
        ProcessLogic(logic_raw) if logic_raw in _valid_logic else ProcessLogic.splitter
    )
    stock_raw = form.get("stock", StockConfig.no_stock.value)
    tc_raw = form.get("tc_config", "No TC")
    process = Process(
        id=new_id,
        name=form.get("name", f"Process {new_id}"),
        logic=logic,
        stock=StockConfig(stock_raw)
        if stock_raw in _valid_stock
        else StockConfig.no_stock,
        tc_config=_tc_for(logic, TCConfig(tc_raw) if tc_raw in _valid_tc else TCConfig.no_tc),
        fomp=_parse_fomp(form) if logic == ProcessLogic.fomp else None,
        dsm=_parse_dsm_component(form) if logic == ProcessLogic.dsm_component
            else _parse_dsm(form) if logic == ProcessLogic.dsm else None,
        lfg=_parse_lfg(form) if logic == ProcessLogic.lfg else None,
        flowcap=_parse_flowcap(form, new_id) if logic == ProcessLogic.flowcap else None,
        input_substitution=_parse_input_substitution(form, cfg, new_id)
        if logic == ProcessLogic.input_substitution
        else None,
    )
    cfg.processes.append(process)
    storage.save_case_study(cfg)
    # Land on the full editor so module parameters (FOMP/DSM/LFG/FlowCap) can
    # be configured in one complete place rather than a duplicated add form.
    return RedirectResponse(f"/{name}/processes/{new_id}/edit", status_code=303)


@router.get("/{name}/processes/{pid}/edit")
async def process_edit_form(request: Request, name: str, pid: int):
    cfg = storage.load_case_study(name)
    process = next((p for p in cfg.processes if p.id == pid), None)
    if not process:
        raise HTTPException(404)
    return templates.TemplateResponse(
        request,
        "process_edit.html",
        _ctx(
            cfg=cfg,
            process=process,
            logic_options=_logic_options_for(process),
            stock_options=list(StockConfig),
            tc_options=list(TCConfig),
            input_substitution_residual_flow=input_substitution_residual_flow(cfg, process),
        ),
    )


@router.post("/{name}/processes/{pid}/edit")
async def process_edit_save(request: Request, name: str, pid: int):
    form = await request.form()
    cfg = storage.load_case_study(name)
    process = next((p for p in cfg.processes if p.id == pid), None)
    if not process:
        raise HTTPException(404)

    _valid_logic = {e.value for e in ProcessLogic}
    _valid_stock = {e.value for e in StockConfig}
    _valid_tc = {e.value for e in TCConfig}
    logic_raw = form.get("logic", process.logic.value)
    logic = ProcessLogic(logic_raw) if logic_raw in _valid_logic else process.logic
    stock_raw = form.get("stock", process.stock.value)
    tc_raw = form.get("tc_config", process.tc_config.value)
    was_input_specific = process.logic in INPUT_SPECIFIC_LOGICS
    process.name = form.get("name", process.name)
    process.logic = logic
    process.stock = (
        StockConfig(stock_raw) if stock_raw in _valid_stock else process.stock
    )
    process.tc_config = _tc_for(
        logic, TCConfig(tc_raw) if tc_raw in _valid_tc else TCConfig.no_tc, was_input_specific
    )
    process.fomp = _parse_fomp(form) if logic == ProcessLogic.fomp else None
    process.dsm = (
        _parse_dsm_component(form) if logic == ProcessLogic.dsm_component
        else _parse_dsm(form) if logic == ProcessLogic.dsm
        else None
    )
    process.lfg = _parse_lfg(form) if logic == ProcessLogic.lfg else None
    process.flowcap = _parse_flowcap(form, pid) if logic == ProcessLogic.flowcap else None
    process.input_substitution = (
        _parse_input_substitution(form, cfg, pid)
        if logic == ProcessLogic.input_substitution
        else None
    )

    # If the process no longer carries an initial stock, drop any orphaned entry
    # so it can't linger in the config (and silently feed the engine).
    if process.stock not in (
        StockConfig.initial_stock_cohort,
        StockConfig.initial_stock_decay,
    ):
        cfg.initial_stocks = [s for s in cfg.initial_stocks if s.process_id != pid]

    # Same for the BOM entry when the logic leaves BOM_Assembler — otherwise it
    # keeps exporting rows and re-attaches to whatever process later holds this
    # ID.
    if process.logic != ProcessLogic.bom_assembler:
        cfg.bom_assembly = [e for e in cfg.bom_assembly if e.process_id != pid]

    # When the logic leaves Input, flow data / compositions on its outgoing
    # flows become unreachable in the editors but would still prescribe the
    # flows in the engine — drop them. Process 0 stays exempt: the composition
    # editor always treats it as the system boundary.
    # Input_Substitution is a drop-in variant of Input (flows._input_flows,
    # consistency.py): its demand series lives on its residual outflow and all
    # its outflows carry compositions, so only flow data on its other
    # outflows is stranded. Purging everything here deleted the demand series
    # on every save of the process.
    if process.logic != ProcessLogic.input and pid != 0:
        outgoing = {f.id for f in cfg.flows if f.from_process == pid}
        if process.logic == ProcessLogic.input_substitution:
            residual = input_substitution_residual_flow(cfg, process)
            keep = {residual.id} if residual is not None else set()
            cfg.flow_data = [
                fd for fd in cfg.flow_data
                if fd.flow_id not in outgoing or fd.flow_id in keep
            ]
        else:
            cfg.flow_data = [fd for fd in cfg.flow_data if fd.flow_id not in outgoing]
            cfg.flow_compositions = [
                fc for fc in cfg.flow_compositions if fc.flow_id not in outgoing
            ]

    storage.save_case_study(cfg)
    return RedirectResponse(f"/{name}/processes/{pid}/edit?saved=1", status_code=303)


@router.post("/{name}/processes/{pid}/delete")
async def process_delete(name: str, pid: int):
    cfg = storage.load_case_study(name)
    _delete_process_cascade(cfg, pid)
    storage.save_case_study(cfg)
    return RedirectResponse(f"/{name}/processes", status_code=303)


@router.post("/{name}/processes/renumber")
async def processes_renumber(name: str):
    cfg = storage.load_case_study(name)
    _compact_process_ids(cfg)
    storage.save_case_study(cfg)
    return RedirectResponse(f"/{name}/processes", status_code=303)
