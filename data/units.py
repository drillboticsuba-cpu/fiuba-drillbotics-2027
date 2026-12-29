"""Unit conversions.

OpenLab and most servers work in SI (m³/s, rev/s, N, Pa, m/s), but people
think in L/min, rev/min, kN, MPa and m/h. Every conversion in the project goes
through here: that way a unit error is fixed in a single place.
"""

# --- flow rate ---
def lpm_to_m3s(lpm: float) -> float:
    """L/min -> m³/s (1 m³/s = 60 000 L/min)."""
    return lpm / 60_000.0


def m3s_to_lpm(m3s: float) -> float:
    """m³/s -> L/min."""
    return m3s * 60_000.0


# --- rotation ---
def rpm_to_revs(rpm: float) -> float:
    """rev/min -> rev/s."""
    return rpm / 60.0


def revs_to_rpm(revs: float) -> float:
    """rev/s -> rev/min."""
    return revs * 60.0


# --- force ---
def kn_to_n(kn: float) -> float:
    return kn * 1_000.0


def n_to_kn(n: float) -> float:
    return n / 1_000.0


# --- torque ---
def knm_to_nm(knm: float) -> float:
    return knm * 1_000.0


def nm_to_knm(nm: float) -> float:
    return nm / 1_000.0


# --- pressure ---
def mpa_to_pa(mpa: float) -> float:
    return mpa * 1e6


def pa_to_mpa(pa: float) -> float:
    return pa / 1e6


# --- rate of penetration ---
def mh_to_ms(mh: float) -> float:
    """m/h -> m/s."""
    return mh / 3_600.0


def ms_to_mh(ms: float) -> float:
    """m/s -> m/h."""
    return ms * 3_600.0


# Equivalent units we accept when matching D-WIS signals.
# Key: the project's canonical unit. Value: ways it may be written.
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
    "kg/m3": {"kg/m3", "kg/m³", "kg.m-3"},
    "bool": {"bool", "boolean", ""},
}


def same_unit(a: str | None, b: str | None) -> bool:
    """True if two unit strings represent the same unit."""
    if a is None or b is None:
        return False
    a, b = a.strip(), b.strip()
    if a == b:
        return True
    for forms in ALIASES.values():
        if a in forms and b in forms:
            return True
    return False
