"""Descubrimiento de señales por su significado (D-WIS).

La guía 2027 (§7.2) prohíbe fijar identificadores de nodo: hay que recorrer el
servidor, emparejar cada señal por nombre y unidad, y verificar permisos de
lectura/escritura al iniciar. Si falta una señal obligatoria, no se arranca.

Los criterios de búsqueda viven en config/config.yaml, no en el código, porque
el día de la prueba las señales pueden cambiar.

IMPORTANTE: la forma exacta en que el servidor oficial expone la semántica
D-WIS (nombres, propiedades, unidades) se confirma cuando Drillbotics publique la
imagen Docker. Por ahora se lee la unidad de una propiedad "Unit" o de la
propiedad estándar OPC UA "EngineeringUnits".
"""
from __future__ import annotations

from dataclasses import dataclass

from asyncua import Node, ua

from data.units import same_unit


@dataclass
class SignalSpec:
    role: str               # nombre interno: torque, rpm_sp, ...
    keywords: list[str]     # todas deben aparecer en el nombre del nodo
    unit: str               # unidad esperada
    write: bool = False     # True si es un set-point
    required: bool = True
    exclude: list[str] = ()  # palabras que NO deben aparecer (evita confundir medición con set-point)


class MissingSignals(RuntimeError):
    pass


def specs_from_config(cfg: dict) -> list[SignalSpec]:
    return [SignalSpec(role=r, **v) for r, v in cfg["senales"].items()]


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
    """Recorre el árbol completo y devuelve los nodos que son variables."""
    found, stack = [], [root]
    while stack:
        node = stack.pop()
        for child in await node.get_children():
            stack.append(child)
            if await child.read_node_class() == ua.NodeClass.Variable:
                found.append(child)
    return found


async def discover(root: Node, specs: list[SignalSpec]) -> tuple[dict[str, Node], list[str]]:
    """Devuelve ({rol: nodo}, [avisos]). Lanza MissingSignals si falta una obligatoria."""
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
                notes.append(f"{spec.role}: '{name}' coincide en nombre pero la unidad es {unit!r}, se esperaba {spec.unit!r}")
                continue
            access = await node.get_user_access_level()
            if spec.write and ua.AccessLevel.CurrentWrite not in access:
                notes.append(f"{spec.role}: '{name}' no se puede escribir")
                continue
            if not spec.write and ua.AccessLevel.CurrentRead not in access:
                notes.append(f"{spec.role}: '{name}' no se puede leer")
                continue
            matched[spec.role] = node

    missing = [s.role for s in specs if s.required and s.role not in matched]
    optional_missing = [s.role for s in specs if not s.required and s.role not in matched]
    if optional_missing:
        notes.append(f"opcionales no encontradas: {sorted(optional_missing)}")
    if missing:
        raise MissingSignals(f"No se arranca: faltan señales obligatorias {sorted(missing)}. Avisos: {notes}")
    return matched, notes
