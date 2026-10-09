from __future__ import annotations

import os
import re
import threading
from pathlib import Path

import yaml

from systemdefiner.models.config_schema import (
    CaseStudyConfig,
    ProcessLogic,
    StockConfig,
)

_INITIAL_STOCK_CONFIGS = (
    StockConfig.initial_stock_cohort,
    StockConfig.initial_stock_decay,
)


def _prune_orphan_initial_stocks(config: CaseStudyConfig) -> None:
    """Drop initial-stock entries that no longer belong to an initial-stock process.

    An entry is an orphan when its process was deleted, its stock type changed
    away from an InitialStock variant, or it was imported onto a process (e.g.
    the boundary) that never carries one. The engine silently ignores such
    entries, so we enforce the invariant on every save regardless of route.
    """
    valid = {p.id for p in config.processes if p.stock in _INITIAL_STOCK_CONFIGS}
    config.initial_stocks = [s for s in config.initial_stocks if s.process_id in valid]


def _prune_orphan_bom(config: CaseStudyConfig) -> None:
    """Drop BOM entries whose process is gone or no longer a BOM_Assembler —
    same invariant-on-save pattern as the initial stocks."""
    valid = {p.id for p in config.processes if p.logic == ProcessLogic.bom_assembler}
    config.bom_assembly = [e for e in config.bom_assembly if e.process_id in valid]


CASE_STUDIES_DIR = Path("01_data/01_input/case_studies")
# Shipped tutorial studies follow the T## naming convention (matches the
# .gitignore whitelist). Detected by name so the index page can collapse them
# into a separate section regardless of the editable `group` field.
_TUTORIAL_NAME_RE = re.compile(r"^T\d{2}[A-Za-z]?_")
_locks: dict[str, threading.Lock] = {}
_locks_lock = threading.Lock()


class CaseStudyNotFound(Exception):
    """Raised when a case study does not exist or its name is unsafe."""

    def __init__(self, name: str):
        self.name = name
        super().__init__(f"Case study '{name}' not found")


def _lock_for(name: str) -> threading.Lock:
    with _locks_lock:
        if name not in _locks:
            _locks[name] = threading.Lock()
        return _locks[name]


def _is_safe_name(name: str) -> bool:
    """Reject names that could escape CASE_STUDIES_DIR (path traversal)."""
    if not name or name in (".", ".."):
        return False
    if "/" in name or "\\" in name or "\0" in name:
        return False
    base = CASE_STUDIES_DIR.resolve()
    try:
        target = (base / name).resolve()
    except (OSError, ValueError):
        return False
    return target.parent == base


def _config_path(name: str) -> Path:
    if not _is_safe_name(name):
        raise ValueError(f"Invalid case-study name: {name!r}")
    return CASE_STUDIES_DIR / name / "config.yaml"


def list_case_studies() -> list[dict]:
    CASE_STUDIES_DIR.mkdir(parents=True, exist_ok=True)
    results = []
    for folder in sorted(CASE_STUDIES_DIR.iterdir()):
        if not folder.is_dir():
            continue
        cfg_file = folder / "config.yaml"
        if not cfg_file.exists():
            continue
        try:
            cfg = load_case_study(folder.name)
            results.append(
                {
                    "name": folder.name,
                    "group": cfg.group,
                    "elements": ", ".join(cfg.model.elements),
                    "processes": len(cfg.processes),
                    "flows": len(cfg.flows),
                    "modified": cfg_file.stat().st_mtime,
                    "is_tutorial": bool(_TUTORIAL_NAME_RE.match(folder.name)),
                    "description": cfg.description,
                    "readonly": cfg.readonly,
                }
            )
        except Exception:
            results.append(
                {
                    "name": folder.name,
                    "group": "",
                    "elements": "—",
                    "processes": "?",
                    "flows": "?",
                    "modified": cfg_file.stat().st_mtime,
                    "is_tutorial": bool(_TUTORIAL_NAME_RE.match(folder.name)),
                }
            )
    return results


def load_case_study(name: str) -> CaseStudyConfig:
    if not _is_safe_name(name):
        raise CaseStudyNotFound(name)
    path = _config_path(name)
    if not path.exists():
        raise CaseStudyNotFound(name)
    with _lock_for(name):
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    # The folder name is authoritative. A hand-copied study can carry a stale
    # internal `name:` (e.g. heatpumps_1 containing "name: tracer") — honoring
    # it would make save_case_study silently write every edit to the OTHER
    # study's folder.
    raw["name"] = name
    return CaseStudyConfig.model_validate(raw)


def save_case_study(config: CaseStudyConfig) -> None:
    _prune_orphan_initial_stocks(config)
    _prune_orphan_bom(config)
    # Normalize: processes sorted by ID. Several consumers historically
    # assumed list position == process ID; keeping the stored order canonical
    # removes that bug class at the source (process_new appends gap-filling
    # IDs at the end of the list).
    config.processes.sort(key=lambda p: p.id)
    # Plot labels of removed elements would only linger in the YAML.
    config.model.element_labels = {
        e: t for e, t in config.model.element_labels.items() if e in config.model.elements
    }
    path = _config_path(config.name)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = config.model_dump(mode="json")
    # Flow roles are rare; an ordinary TC row stays as it was written before
    # roles existed instead of growing three default keys on every save.
    for tc in data.get("transfer_coefficients", []):
        if tc.get("scope") == "all":
            tc.pop("scope")
        if not tc.get("pure_elements"):
            tc.pop("pure_elements", None)
        if tc.get("amount") == "share":
            tc.pop("amount")
    text = yaml.dump(
        data, default_flow_style=False, allow_unicode=True, sort_keys=False
    )
    with _lock_for(config.name):
        path.write_text(text, encoding="utf-8")


def editing_unlocked() -> bool:
    """Maintainer switch: BIODYM_EDIT_TUTORIALS=1 lifts the read-only lock."""
    return os.environ.get("BIODYM_EDIT_TUTORIALS", "").lower() in ("1", "true", "yes")


def copy_name_for(src: str) -> str:
    """Default name for a duplicate that no glob mistakes for a tutorial.

    ``T06_First_Order_Decay_copy`` would match ``.gitignore``'s tracked
    ``case_studies/T[0-9][0-9]_*`` pattern and the golden-suite glob, so
    tutorial copies get a ``My_`` prefix instead of a ``_copy`` suffix.
    """
    base = f"My_{src}" if _TUTORIAL_NAME_RE.match(src) else f"{src}_copy"
    name, i = base, 2
    while case_study_exists(name):
        name = f"{base}_{i}"
        i += 1
    return name


def clone_case_study(src: str, dst: str) -> None:
    """Copy a case study (config + diagram) to a new name. Raises on bad input."""
    if not _is_safe_name(src) or not _is_safe_name(dst):
        raise ValueError("Invalid case-study name.")
    if not case_study_exists(src):
        raise CaseStudyNotFound(src)
    if case_study_exists(dst):
        raise ValueError(f"Case study '{dst}' already exists.")
    cfg = load_case_study(src)
    cfg.name = dst
    # A copy is the reader's own study: editable, and not filed as a tutorial.
    cfg.readonly = False
    if cfg.group == "Tutorials":
        cfg.group = ""
    save_case_study(cfg)
    diagram = diagram_path(src)
    if diagram:
        (CASE_STUDIES_DIR / dst).mkdir(parents=True, exist_ok=True)
        (CASE_STUDIES_DIR / dst / diagram.name).write_bytes(diagram.read_bytes())


def _force_rmtree(path: Path) -> None:
    """Remove a directory tree, tolerating Windows read-only/locked files.

    shutil.rmtree fails on Windows when a file is read-only (PermissionError)
    or briefly held by another handle. Clear the read-only bit on error and
    retry a few times before giving up.
    """
    import shutil
    import os
    import stat
    import time

    def _on_error(func, p, exc_info):
        try:
            os.chmod(p, stat.S_IWRITE)
            func(p)
        except OSError:
            raise

    last_exc: Exception | None = None
    for _ in range(3):
        try:
            shutil.rmtree(path, onerror=_on_error)
            return
        except OSError as exc:  # e.g. file still locked by another process
            last_exc = exc
            time.sleep(0.2)
    if path.exists() and last_exc is not None:
        raise last_exc


def delete_case_study(name: str) -> None:
    if not _is_safe_name(name):
        raise ValueError(f"Invalid case-study name: {name!r}")
    path = CASE_STUDIES_DIR / name
    if path.exists():
        _force_rmtree(path)
    with _locks_lock:
        _locks.pop(name, None)


def case_study_exists(name: str) -> bool:
    if not _is_safe_name(name):
        return False
    return _config_path(name).exists()


# ── Model diagram (user-uploaded image, e.g. a draw.io PNG) ──────────────────
_DIAGRAM_EXTS = {".png", ".jpg", ".jpeg", ".svg", ".gif", ".webp"}


def diagram_path(name: str) -> Path | None:
    """Return the stored diagram image for a study, or None if there isn't one."""
    if not _is_safe_name(name):
        return None
    folder = CASE_STUDIES_DIR / name
    if not folder.is_dir():
        return None
    for p in sorted(folder.glob("diagram.*")):
        if p.suffix.lower() in _DIAGRAM_EXTS:
            return p
    return None


def save_diagram(name: str, filename: str, content: bytes) -> None:
    """Store (replace) the study's diagram image. Raises ValueError on bad input."""
    if not _is_safe_name(name):
        raise ValueError(f"Invalid case-study name: {name!r}")
    ext = Path(filename or "").suffix.lower()
    if ext not in _DIAGRAM_EXTS:
        raise ValueError(
            f"Unsupported image type '{ext or '(none)'}'. "
            f"Allowed: {', '.join(sorted(_DIAGRAM_EXTS))}"
        )
    folder = CASE_STUDIES_DIR / name
    folder.mkdir(parents=True, exist_ok=True)
    for p in folder.glob("diagram.*"):  # drop any previous diagram
        p.unlink()
    (folder / f"diagram{ext}").write_bytes(content)


def delete_diagram(name: str) -> None:
    import os
    import stat

    if not _is_safe_name(name):
        return
    folder = CASE_STUDIES_DIR / name
    if folder.is_dir():
        for p in folder.glob("diagram.*"):
            try:
                p.unlink()
            except PermissionError:
                os.chmod(p, stat.S_IWRITE)
                p.unlink()
