"""Study list for the dashboard's picker, plus the "recently used" memory.

Same grouping as the SystemDefiner start page (systemdefiner.tutorials), so a
reader finds a tutorial under the same topic in both apps. The recent list is
per user, outside the repository: ~/.biodym/recent_studies.json.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASE_STUDIES_DIR = ROOT / "01_data" / "01_input" / "case_studies"
RECENT_FILE = Path.home() / ".biodym" / "recent_studies.json"
RECENT_MAX = 5

#: Dropdown value of the "Other file…" entry (shows the path field).
OTHER = "__other__"


def config_path(name: str) -> str:
    """Path of a study's config.yaml, relative to the repo root when possible."""
    path = CASE_STUDIES_DIR / name / "config.yaml"
    try:
        return str(path.relative_to(ROOT)).replace("\\", "/")
    except ValueError:
        return str(path)


def study_names() -> list[str]:
    if not CASE_STUDIES_DIR.is_dir():
        return []
    return sorted(p.parent.name for p in CASE_STUDIES_DIR.glob("*/config.yaml"))


# ── Recently used ─────────────────────────────────────────────────────────────

def read_recent(path: Path | None = None) -> list[str]:
    path = path or RECENT_FILE
    try:
        names = json.loads(path.read_text(encoding="utf-8"))
        return [n for n in names if isinstance(n, str)][:RECENT_MAX]
    except (OSError, ValueError):
        return []


def remember(name: str, path: Path | None = None) -> list[str]:
    """Move ``name`` to the front of the recent list; never raises."""
    path = path or RECENT_FILE
    names = [name] + [n for n in read_recent(path) if n != name]
    names = names[:RECENT_MAX]
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(names, indent=1), encoding="utf-8")
    except OSError:
        pass
    return names


# ── Picker options ────────────────────────────────────────────────────────────

def _header(text: str) -> tuple[str, None]:
    # ipywidgets.Dropdown has no option groups; a header row carries value None
    # and the dashboard ignores selecting it.
    return (f"──  {text}  ──", None)


def picker_options(recent: list[str] | None = None) -> list[tuple[str, str | None]]:
    """(label, value) pairs: recent · own studies · tutorials by topic · fixtures · other.

    The value is a study folder name, ``OTHER``, or None for a group header.
    """
    from systemdefiner import storage, tutorials

    names = study_names()
    present = set(names)
    is_tut = {n: bool(storage._TUTORIAL_NAME_RE.match(n)) for n in names}
    studies = [{"name": n, "description": _description(n)} for n in names if is_tut[n]]
    topics, fixtures = tutorials.grouped(studies)
    cards = {c["name"]: c for _, cs in topics for c in cs} | {c["name"]: c for c in fixtures}

    def label(n: str) -> str:
        c = cards.get(n)
        return f"{c['num']} · {c['title']}" if c and c.get("num") else n

    options: list[tuple[str, str | None]] = []
    recent = [n for n in (recent or []) if n in present]
    if recent:
        options.append(_header("Recently used"))
        options += [(label(n), n) for n in recent]
    own = [n for n in names if not is_tut[n]]
    if own:
        options.append(_header("Your studies"))
        options += [(n, n) for n in own]
    for topic, cs in topics:
        options.append(_header(f"Tutorials · {topic}"))
        options += [(label(c["name"]), c["name"]) for c in cs]
    if fixtures:
        options.append(_header("Test fixtures"))
        options += [(c["name"], c["name"]) for c in fixtures]
    options.append(_header("Elsewhere"))
    options.append(("Other file (Excel or YAML path)…", OTHER))
    return options


def _description(name: str) -> str:
    import yaml

    try:
        with open(CASE_STUDIES_DIR / name / "config.yaml", encoding="utf-8") as fh:
            return (yaml.safe_load(fh) or {}).get("description", "") or ""
    except (OSError, ValueError):
        return ""


def name_from_path(path: str) -> str | None:
    """Study folder name if ``path`` is a case-study config.yaml, else None."""
    p = Path(os.path.normpath(path))
    if p.name == "config.yaml" and p.parent.parent.name == "case_studies":
        return p.parent.name
    return None
