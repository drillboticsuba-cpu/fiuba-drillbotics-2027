"""Signal discovery by meaning (D-WIS).

The 2027 guidelines (§7.2) forbid hard-coding node identifiers: the server must
be browsed, each signal matched by name and unit, and read/write permissions
verified at startup. If a required signal is missing, the system does not start.

The search criteria live in config/config.yaml, not in the code, because the
signals may change on test day.

IMPORTANT: the exact way the official server exposes D-WIS semantics (names,
properties, units) will be confirmed when Drillbotics publishes the Docker
image. For now the unit is read from a "Unit" property or from the standard
OPC UA "EngineeringUnits" property.
"""
from __future__ import annotations

from dataclasses import dataclass

from asyncua import Node, ua

from data.units import same_unit


@dataclass
class SignalSpec:
    role: str               # internal name: torque, rpm_sp, ...
    keywords: list[str]     # all must appear in the node name
    unit: str               # expected unit
    write: bool = False     # True if it is a set-point
    required: bool = True
    exclude: list[str] = ()  # words that must NOT appear (avoids mistaking a measurement for a set-point)


class MissingSignals(RuntimeError):
    pass


def specs_from_config(cfg: dict) -> list[SignalSpec]:
    return [SignalSpec(role=r, **v) for r, v in cfg["signals"].items()]


async def node_unit(node: Node) -> str | None:
    for prop in await node.get_properties():
        name = (await prop.read_browse_name()).Name
        if name == "Unit":
            return str(await prop.read_value())
        if name == "EngineeringUnits":
            eu = await prop.read_value()
            return eu.DisplayName.Text if eu and eu.DisplayName else None
    return None


async def all_variables(root: Node) -> list[Node]:
    """Walk the tree and return the nodes that are variables.

    Namespace 0 (the standard OPC UA `Server` object: thousands of diagnostic
    nodes) is skipped: process signals always live in the vendor's namespace.
    Skipping it makes discovery, and every reconnection, several times faster.
    """
    found, stack = [], [root]
    while stack:
        node = stack.pop()
        for child in await node.get_children():
            if child.nodeid.NamespaceIndex == 0:
                continue
            stack.append(child)
            if await child.read_node_class() == ua.NodeClass.Variable:
                found.append(child)
    return found


async def discover(root: Node, specs: list[SignalSpec]) -> tuple[dict[str, Node], list[str]]:
    """Return ({role: node}, [notes]). Raise MissingSignals if a required one is missing."""
    matched: dict[str, Node] = {}
    notes: list[str] = []
    for node in await all_variables(root):
        name = (await node.read_browse_name()).Name.lower().replace("_", "")
        for spec in specs:
            if spec.role in matched:
                continue
            if not all(k.lower() in name for k in spec.keywords):
                continue
            if any(x.lower() in name for x in spec.exclude):
                continue
            unit = await node_unit(node)
            if not same_unit(unit, spec.unit):
                notes.append(f"{spec.role}: '{name}' matches by name but its unit is {unit!r}, expected {spec.unit!r}")
                continue
            access = await node.get_user_access_level()
            if spec.write and ua.AccessLevel.CurrentWrite not in access:
                notes.append(f"{spec.role}: '{name}' is not writable")
                continue
            if not spec.write and ua.AccessLevel.CurrentRead not in access:
                notes.append(f"{spec.role}: '{name}' is not readable")
                continue
            matched[spec.role] = node

    missing = [s.role for s in specs if s.required and s.role not in matched]
    optional_missing = [s.role for s in specs if not s.required and s.role not in matched]
    if optional_missing:
        notes.append(f"optional signals not found: {sorted(optional_missing)}")
    if missing:
        raise MissingSignals(f"Not starting: missing required signals {sorted(missing)}. Notes: {notes}")
    return matched, notes
