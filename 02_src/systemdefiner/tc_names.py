"""The TC parameter-name convention, in one place.

Transfer coefficients reach the engine as named ODYM parameters. The name is
*derived* -- it is rebuilt from the model on every export -- so every module that
recognises or rewrites one has to agree on its shape, and until this module
existed the pattern was spelled out separately in ``consistency.py``,
``cascades.py``, ``routers/elements.py`` and ``data_loader.py``.

The convention::

    TC_E{n}_{from:02d}_{to:02d}              aggregate
    TC_E{n}_{from:02d}_{to:02d}_via{via:02d} input-specific

``n`` is the 1-based index into ``cfg.model.elements`` (E1 = material). ``from``
and ``to`` are the endpoints of the flow the coefficient drives. ``via``, when
present, is the source process of the *inflow* the coefficient applies to -- see
``engine/solver.py``.

Note what the name does **not** carry: the flow ID. Two flows sharing a
(from, to) pair therefore export the same name, which ``consistency.py`` reports
rather than silently tolerating.

``data_loader._tc_param_name`` deliberately mirrors ``build()`` instead of
importing it: ``systemdefiner`` must not become an engine dependency. They are
pinned together by ``04_tests/test_tc_naming_parity.py``.
"""
from __future__ import annotations

import re
from typing import NamedTuple, Optional

#: Matches both forms. Group 4 is None for an aggregate name.
#:
#: Anchored, and used with ``fullmatch`` throughout -- a partial match would let
#: ``TC_E1_09_27_via10`` read as the aggregate ``TC_E1_09_27`` and be rewritten
#: as one, silently discarding the inflow it applies to.
TC_NAME = re.compile(r"^TC_E(\d+)_(\d+)_(\d+)(?:_via(\d+))?$")


class TCName(NamedTuple):
    """A parsed TC parameter name."""

    element_index: int  # 1-based; 1 is material
    from_process: int
    to_process: int
    via: Optional[int]  # None for an aggregate coefficient

    @property
    def is_input_specific(self) -> bool:
        return self.via is not None


def build(element_index: int, from_process: int, to_process: int, via=None) -> str:
    """Build a TC parameter name. ``via=None`` gives the aggregate form."""
    name = f"TC_E{element_index}_{from_process:02d}_{to_process:02d}"
    return name if via is None else f"{name}_via{via:02d}"


def parse(name: str) -> Optional[TCName]:
    """Parse a TC parameter name, or return None if it is not one."""
    m = TC_NAME.fullmatch((name or "").strip())
    if not m:
        return None
    return TCName(
        element_index=int(m.group(1)),
        from_process=int(m.group(2)),
        to_process=int(m.group(3)),
        via=int(m.group(4)) if m.group(4) is not None else None,
    )


def references_process(name: str, pid: int) -> bool:
    """Whether a TC name embeds ``pid`` in any position.

    ``via`` counts. Deleting a process must purge the rows routing *through* it,
    not only those it is an endpoint of -- otherwise the row survives to
    retarget whichever process next reuses the freed ID.
    """
    parsed = parse(name)
    if parsed is None:
        return False
    return pid in (parsed.from_process, parsed.to_process, parsed.via)


def remap_processes(name: str, id_map: dict) -> str:
    """Rewrite the process IDs a TC name embeds, using ``id_map``.

    Returns the name unchanged unless *every* ID it carries has a mapping. A
    partial rewrite is worse than none: it would leave one endpoint pointing at
    whichever process inherited the old ID, which still parses and still looks
    valid.
    """
    parsed = parse(name)
    if parsed is None:
        return name
    needed = [parsed.from_process, parsed.to_process]
    if parsed.via is not None:
        needed.append(parsed.via)
    if any(pid not in id_map for pid in needed):
        return name
    return build(
        parsed.element_index,
        id_map[parsed.from_process],
        id_map[parsed.to_process],
        None if parsed.via is None else id_map[parsed.via],
    )


def remap_element_index(name: str, element_map: dict) -> str:
    """Rewrite the E{n} position after the element list was reordered.

    Names whose position has no mapping (the element was removed) come back
    unchanged; the consistency checker reports them.
    """
    parsed = parse(name)
    if parsed is None or parsed.element_index not in element_map:
        return name
    return build(
        element_map[parsed.element_index],
        parsed.from_process,
        parsed.to_process,
        parsed.via,
    )
