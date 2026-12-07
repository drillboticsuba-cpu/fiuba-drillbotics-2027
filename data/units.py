"""Conversiones de unidades.

OpenLab y la mayoría de los servidores trabajan en SI (m³/s, rev/s, N, Pa, m/s),
pero la gente piensa en L/min, rev/min, kN, MPa y m/h. Toda conversión del
proyecto pasa por acá: así un error de unidades se corrige en un solo lugar.
"""

# --- caudal ---
def lpm_to_m3s(lpm: float) -> float:
    """L/min -> m³/s (1 m³/s = 60 000 L/min)."""
    return lpm / 60_000.0


def m3s_to_lpm(m3s: float) -> float:
    """m³/s -> L/min."""
    return m3s * 60_000.0


# --- rotación ---
def rpm_to_revs(rpm: float) -> float:
    """rev/min -> rev/s."""
    return rpm / 60.0


def revs_to_rpm(revs: float) -> float:
    """rev/s -> rev/min."""
    return revs * 60.0


# --- fuerza ---
def kn_to_n(kn: float) -> float:
    return kn * 1_000.0


def n_to_kn(n: float) -> float:
    return n / 1_000.0


# --- torque ---
def knm_to_nm(knm: float) -> float:
    return knm * 1_000.0


def nm_to_knm(nm: float) -> float:
    return nm / 1_000.0


# --- presión ---
def mpa_to_pa(mpa: float) -> float:
    return mpa * 1e6


def pa_to_mpa(pa: float) -> float:
    return pa / 1e6


# --- velocidad de avance ---
def mh_to_ms(mh: float) -> float:
    """m/h -> m/s."""
    return mh / 3_600.0


def ms_to_mh(ms: float) -> float:
    """m/s -> m/h."""
    return ms * 3_600.0


# Unidades equivalentes que aceptamos al emparejar señales D-WIS.
# Clave: unidad canónica del proyecto. Valor: formas en que puede venir escrita.
ALIASES = {
    "kN.m": {"kN.m", "kN·m", "kNm", "kN m"},
    "N.m": {"N.m", "N·m", "Nm", "N m"},
    "rev/min": {"rev/min", "rpm", "RPM", "1/min"},
    "rev/s": {"rev/s", "1/s", "Hz"},
    "L/min": {"L/min", "l/min", "lpm", "LPM"},
    "m3/s": {"m3/s", "m³/s"},
    "kN": {"kN"},
    "N": {"N"},
    "MPa": {"MPa"},
    "Pa": {"Pa"},
    "m": {"m"},
    "m/h": {"m/h"},
    "bool": {"bool", "boolean", ""},
}


def same_unit(a: str | None, b: str | None) -> bool:
    """True si dos textos de unidad representan la misma unidad."""
    if a is None or b is None:
        return False
    a, b = a.strip(), b.strip()
    if a == b:
        return True
    for forms in ALIASES.values():
        if a in forms and b in forms:
            return True
    return False
