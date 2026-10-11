# -*- coding: utf-8 -*-
"""
Transformer flow roles: outflows derived from the element hierarchy.

A Transformer applies one transfer coefficient per element and outflow, each
normalised on its own. A rule such as "only carbon goes to the atmosphere,
everything else to the water & nutrient cycle" then needs DM = TC on the gas
flow — a coupling that per-element coefficients can only reproduce by hand, for
one inflow composition. Change the composition, a scenario value or a Monte
Carlo draw, and the hand-fitted values stop matching (more carbon than dry
matter on the gas flow).

Roles state the rule instead of its numbers. Every outflow of a Transformer has
two attributes:

* **scope** — ``"all"`` elements, or ``"pure"`` in a set S: the flow carries only
  the *closure* C(S) (S plus all its descendants); every other element is zero
  and the ancestors of S are summed from it;
* **amount** — ``"share"`` (TC × inflow, as today) or ``"remainder"`` (inflow
  minus all other outflows).

=================  ======================  =========================
scope \\ amount     share                   remainder
=================  ======================  =========================
all                normal Transformer TC   rest of every element
pure {S}           e.g. vapour {WC} × 0.8  e.g. gas {TC}: C not in char
=================  ======================  =========================

The derived outflows are recomputed from the *actual* inflow of every solver
pass, so the coupling holds in deterministic runs, scenarios and every Monte
Carlo draw alike. A process without roles never reaches this module.

The same machinery serves ``Splitter_Remainder`` (``SPLITTER_REMAINDER_LOGIC``):
a Splitter whose share flows carry ONE material coefficient each (composition is
inherited, every element gets the same share) and whose single remainder flow is
``inflow − Σ shares`` for every element. There is no ``pure`` scope there.
Plain Splitter coefficients are fixed per outflow, so in a Monte Carlo run
drawing one share (say a recycling rate α) would leave its siblings fixed and
create or destroy mass; here the remainder follows every draw.

Mathematical notation (see bioDYM_mathematical_formulas.md §Transformer roles):
    Paper symbol        Code variable
    I^e(t)          ←→  inflow[:, idx(e)]
    F_o^e(t)        ←→  outflows[o][:, idx(e)]
    C(S)            ←→  closure(S)  (S and every descendant)
    TC_{o,s}(t)     ←→  pure_share_tcs[o][s]
    α_o(t)          ←→  material TC of share flow o   (Splitter_Remainder)
    F_rest^e(t)     ←→  inflow − Σ_o α_o(t)·I^e(t)    (Splitter_Remainder)
"""

from dataclasses import dataclass

import numpy as np

from . import element_utils as _element_utils

#: Process logics that carry flow roles. Spelled once here — a rename of a logic
#: is a change of this value (plus the ProcessLogic enum value in the
#: SystemDefiner schema, which test_splitter_remainder pins to it).
TRANSFORMER_ROLE_LOGIC = "Transformer_InflowCompositionBased"
SPLITTER_REMAINDER_LOGIC = "Splitter_Remainder"
ROLE_LOGICS = (TRANSFORMER_ROLE_LOGIC, SPLITTER_REMAINDER_LOGIC)

SCOPES = ("all", "pure")
AMOUNTS = ("share", "remainder")

#: A derived amount below ``-NEGATIVE_RTOL * max|inflow of that element|`` is an
#: error: the share flows take more than the process receives.
NEGATIVE_RTOL = 1e-9


class FlowRoleError(ValueError):
    """A role declaration that cannot be applied (always names the process)."""


@dataclass(frozen=True)
class FlowRole:
    """Role of one Transformer outflow. The default is a normal TC flow."""

    scope: str = "all"
    pure_elements: tuple = ()
    amount: str = "share"

    @property
    def is_normal(self):
        return self.scope == "all" and self.amount == "share"

    @classmethod
    def from_spec(cls, spec):
        """Builds a role from a dict (YAML / dataframe row) or returns it as is."""
        if isinstance(spec, FlowRole):
            return spec
        spec = spec or {}
        pure = spec.get("pure_elements") or ()
        if isinstance(pure, str):
            pure = tuple(p.strip() for p in pure.split(",") if p.strip())
        return cls(
            scope=str(spec.get("scope") or "all").strip().lower(),
            pure_elements=tuple(pure),
            amount=str(spec.get("amount") or "share").strip().lower(),
        )


# ─── Hierarchy helpers ───────────────────────────────────────────────────────


class _Tree:
    """Parent/children view of the element hierarchy, material as the root."""

    def __init__(self, elements, element_hierarchy):
        self.elements = list(elements)
        self.children = _element_utils.build_element_children_map(
            element_hierarchy, self.elements
        )
        self.parent = {
            child: parent
            for parent, kids in self.children.items()
            for child in kids
        }
        # An element the hierarchy does not mention hangs directly off material.
        for name in self.elements:
            if name != "material":
                self.parent.setdefault(name, "material")

    def closure(self, name):
        """The element and all its descendants."""
        out, stack = [], [name]
        while stack:
            node = stack.pop()
            out.append(node)
            stack.extend(self.children.get(node, []))
        return out

    def ancestors(self, name):
        """Ancestors below material, nearest first."""
        out, node = [], self.parent.get(name)
        while node and node != "material":
            out.append(node)
            node = self.parent.get(node)
        return out

    def top_level(self):
        return [e for e in self.elements if self.parent.get(e) == "material"]


# ─── Validation ──────────────────────────────────────────────────────────────


def has_roles(roles):
    """True when at least one outflow is not a normal TC flow."""
    return any(not FlowRole.from_spec(r).is_normal for r in (roles or {}).values())


def validate_process_roles(process_id, roles, elements, element_hierarchy):
    """Checks a process's role declarations, independent of any numbers.

    Rules: scope/amount known; a pure flow names ≥ 1 tracked, non-material
    element and no member lies inside another member's closure; the closures of
    pure flows of one process are disjoint (each element has at most one pure
    flow, so at most one flow takes its remainder before the all-scope one); a
    process that uses roles has exactly one all-scope remainder flow, which
    closes the balance of every element.

    Raises
    ------
    FlowRoleError
    """
    roles = {flow: FlowRole.from_spec(spec) for flow, spec in (roles or {}).items()}
    if not has_roles(roles):
        return
    tree = _Tree(elements, element_hierarchy)
    where = f"Process {process_id}"

    covered = {}  # element -> pure flow whose closure contains it
    for flow, role in roles.items():
        if role.scope not in SCOPES:
            raise FlowRoleError(f"{where}, flow {flow}: unknown scope '{role.scope}' (all | pure).")
        if role.amount not in AMOUNTS:
            raise FlowRoleError(
                f"{where}, flow {flow}: unknown amount '{role.amount}' (share | remainder)."
            )
        if role.scope == "all":
            if role.pure_elements:
                raise FlowRoleError(
                    f"{where}, flow {flow}: pure elements {list(role.pure_elements)} "
                    "given, but the scope is 'all'."
                )
            continue
        if not role.pure_elements:
            raise FlowRoleError(f"{where}, flow {flow}: a pure flow needs at least one element.")
        for name in role.pure_elements:
            if name == "material":
                raise FlowRoleError(
                    f"{where}, flow {flow}: 'material' cannot be a pure element "
                    "(a flow pure in material is a normal flow)."
                )
            if name not in tree.elements:
                raise FlowRoleError(
                    f"{where}, flow {flow}: pure element '{name}' is not tracked "
                    f"(elements: {tree.elements})."
                )
        own = set()
        for name in role.pure_elements:
            for member in role.pure_elements:
                if member != name and member in tree.closure(name):
                    raise FlowRoleError(
                        f"{where}, flow {flow}: pure set {list(role.pure_elements)} is "
                        f"nested — '{member}' lies below '{name}'. Name only '{name}'."
                    )
            own.update(tree.closure(name))
        for name in sorted(own):
            if name in covered:
                raise FlowRoleError(
                    f"{where}: flows {covered[name]} and {flow} are both pure in "
                    f"'{name}' (directly or through a parent). The element sets of "
                    "pure flows of one process must not overlap."
                )
            covered[name] = flow

    n_rest = sum(1 for r in roles.values() if r.scope == "all" and r.amount == "remainder")
    if n_rest != 1:
        raise FlowRoleError(
            f"{where}: a process with flow roles needs exactly one remainder flow "
            f"with scope 'all' (found {n_rest}); it closes the balance of every element."
        )


# ─── Derivation ──────────────────────────────────────────────────────────────


def _as_series(value, n_years):
    arr = np.asarray(value, dtype=float)
    return np.full(n_years, float(arr)) if arr.ndim == 0 else arr


def _fill_ancestors_and_material(out, members, tree, idx, mat_idx):
    """Sums a pure flow's ancestors and material from its members' closures."""
    for member in members:
        for anc in tree.ancestors(member):
            out[:, idx[anc]] += out[:, idx[member]]
    out[:, mat_idx] = sum(out[:, idx[e]] for e in tree.top_level())


def derive_role_outflows(
    process_id,
    inflow,
    share_outflows,
    roles,
    elements,
    element_hierarchy,
    pure_share_tcs=None,
    years=None,
):
    """Computes the pure and remainder outflows of one Transformer.

    Parameters
    ----------
    process_id : int
        For error messages.
    inflow : ndarray (T, E)
        Sum of all inflows of the process, columns in ``elements`` order.
    share_outflows : dict
        ``{flow_id: ndarray (T, E)}`` — the all-scope share flows, already
        computed by the normal Transformer kernel.
    roles : dict
        ``{flow_id: FlowRole | dict}`` for every outflow of the process.
    elements : list of str
        ``mfa_system.Elements``; must contain ``"material"``.
    element_hierarchy : dict
        ``{id: {"name": ..., "parent": ...}}`` as on ``mfa_system``.
    pure_share_tcs : dict, optional
        ``{flow_id: {member: scalar | ndarray (T,)}}`` — one coefficient per
        member of S for every pure-share flow.
    years : sequence, optional
        Time axis, for error messages.

    Returns
    -------
    dict
        ``{flow_id: ndarray (T, E)}`` for every pure or remainder outflow.

    Raises
    ------
    FlowRoleError
        On an invalid declaration, a missing pure-share coefficient, or a
        derived amount below zero (the share flows take more than the inflow).
    """
    roles = {flow: FlowRole.from_spec(spec) for flow, spec in roles.items()}
    validate_process_roles(process_id, roles, elements, element_hierarchy)
    pure_share_tcs = pure_share_tcs or {}

    tree = _Tree(elements, element_hierarchy)
    idx = {name: i for i, name in enumerate(tree.elements)}
    mat_idx = idx["material"]
    inflow = np.asarray(inflow, dtype=float)
    n_years = inflow.shape[0]
    where = f"Process {process_id}"

    derived = {}

    # 1. pure + share: one coefficient per member, inherited by its closure.
    for flow, role in roles.items():
        if not (role.scope == "pure" and role.amount == "share"):
            continue
        tcs = pure_share_tcs.get(flow, {})
        out = np.zeros_like(inflow)
        for member in role.pure_elements:
            if member not in tcs:
                raise FlowRoleError(
                    f"{where}, flow {flow}: pure-share flow has no coefficient for "
                    f"'{member}'."
                )
            tc = _as_series(tcs[member], n_years)
            for name in tree.closure(member):
                out[:, idx[name]] = tc * inflow[:, idx[name]]
        _fill_ancestors_and_material(out, role.pure_elements, tree, idx, mat_idx)
        derived[flow] = out

    shares = list(share_outflows.values()) + list(derived.values())
    taken_by_shares = sum(shares) if shares else np.zeros_like(inflow)

    # 2. pure + remainder: what the share flows leave of the closure.
    for flow, role in roles.items():
        if not (role.scope == "pure" and role.amount == "remainder"):
            continue
        out = np.zeros_like(inflow)
        for member in role.pure_elements:
            for name in tree.closure(member):
                j = idx[name]
                out[:, j] = inflow[:, j] - taken_by_shares[:, j]
        _fill_ancestors_and_material(out, role.pure_elements, tree, idx, mat_idx)
        derived[flow] = out

    # 3. all + remainder: closes the balance of every element, material included.
    rest_flow = next(
        f for f, r in roles.items() if r.scope == "all" and r.amount == "remainder"
    )
    others = list(share_outflows.values()) + [
        v for f, v in derived.items() if f != rest_flow
    ]
    derived[rest_flow] = inflow - (sum(others) if others else 0.0)

    # 4. No derived amount may be negative. Report the deepest element first:
    # an excess of TC also drives DM and material negative, but TC is the cause.
    scale = np.max(np.abs(inflow), axis=0)
    depth_order = sorted(
        range(len(tree.elements)),
        key=lambda j: -1 if j == mat_idx else len(tree.ancestors(tree.elements[j])),
        reverse=True,
    )
    for flow, values in derived.items():
        bad = values < -NEGATIVE_RTOL * scale
        if np.any(bad):
            j = next(j for j in depth_order if np.any(bad[:, j]))
            t = int(np.flatnonzero(bad[:, j])[0])
            year = years[t] if years is not None else t
            raise FlowRoleError(
                f"{where}, flow {flow}, element '{tree.elements[j]}', year {year}: "
                f"derived amount {values[t, j]:.6g} < 0 — the share flows take more "
                f"{tree.elements[j]} than the process receives ({inflow[t, j]:.6g})."
            )
    return derived
