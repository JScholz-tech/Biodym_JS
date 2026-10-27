"""Shared template/rendering dependencies for the SystemDefiner routers.

Kept in one place so every router renders through the same Jinja2 environment
(filters, globals) that used to live at the top of ``main.py``.
"""
from __future__ import annotations

from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates
from systemdefiner import nav, overview, storage, terms, tutorials

_HERE = Path(__file__).parent

templates = Jinja2Templates(directory=_HERE / "templates")

# Available in every template (base.html shows the diagram band when present).
templates.env.globals["study_has_diagram"] = (
    lambda name: storage.diagram_path(name) is not None
)

# Two-level study tab bar (see nav.py).
templates.env.globals["study_nav"] = nav.study_nav
templates.env.globals["process_tabs"] = nav.process_tabs
templates.env.globals["tutorial_groups"] = tutorials.grouped
templates.env.globals["error_sections"] = overview.error_sections
templates.env.globals["term_label"] = terms.term_label
templates.env.globals["term_short"] = terms.term_short
templates.env.globals["grouped_options"] = terms.grouped_options
templates.env.globals["terms_help_json"] = terms.help_json

# Read-only tutorials: banner + disabled forms (the middleware in main.py is
# the real guard; this only keeps the page honest about it).
templates.env.globals["study_locked"] = (
    lambda cfg: bool(getattr(cfg, "readonly", False)) and not storage.editing_unlocked()
)

# The logo is inlined (not an <img>) so it takes the top bar's text colour.
_LOGO_SVG = (_HERE / "static" / "biodym-logo.svg").read_text(encoding="utf-8")
templates.env.globals["logo_svg"] = _LOGO_SVG


def _render_markdown(text: str) -> str:
    """Render a study description as sanitized HTML from Markdown.

    Falls back to escaped plain text (with line breaks preserved) if the
    optional markdown/bleach libraries are unavailable.
    """
    text = (text or "").strip()
    if not text:
        return ""
    try:
        import bleach as _bleach
        import markdown as _md

        html = _md.markdown(text, extensions=["extra", "sane_lists", "nl2br"])
        allowed_tags = {
            "p",
            "br",
            "hr",
            "h1",
            "h2",
            "h3",
            "h4",
            "h5",
            "h6",
            "ul",
            "ol",
            "li",
            "strong",
            "em",
            "b",
            "i",
            "code",
            "pre",
            "blockquote",
            "a",
            "table",
            "thead",
            "tbody",
            "tr",
            "th",
            "td",
        }
        allowed_attrs = {"a": ["href", "title"]}
        clean = _bleach.clean(
            html, tags=allowed_tags, attributes=allowed_attrs, strip=True
        )
        return _bleach.linkify(clean)
    except Exception:
        from markupsafe import escape

        return str(escape(text)).replace("\n", "<br>")


templates.env.filters["markdown"] = _render_markdown


def _error_page(request: Request, code: int, message: str):
    return templates.TemplateResponse(
        request,
        "error.html",
        {"code": code, "message": message},
        status_code=code,
    )


def _ctx(**kwargs) -> dict:
    return kwargs
