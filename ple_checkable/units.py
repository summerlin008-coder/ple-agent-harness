"""Deterministic dimensional algebra, engineering unit conversion, and convention checks."""

from __future__ import annotations

import re
from dataclasses import dataclass

# Dimensional exponent vector: (M, L, T, I, Theta)
# Mass (kg), Length (m), Time (s), Electric Current (A), Temperature (K)
DimVec = tuple[int, int, int, int, int]

DIM_ZERO: DimVec = (0, 0, 0, 0, 0)


class UnitConversionError(ValueError):
    """Raised when unit expressions are unknown or dimensionally incompatible."""


@dataclass(frozen=True)
class UnitDef:
    """Base unit entry mapping a symbol to SI scale factor, dimension, and offset."""

    scale: float
    dim: DimVec
    offset_to_si: float = 0.0
    is_delta_temp: bool = False
    pressure_datum: str = ""  # "gauge" or "absolute" or ""


# Canonical SI base units: kg, m, s, A, K
_BASE_UNITS: dict[str, UnitDef] = {
    # Dimensionless
    "": UnitDef(1.0, DIM_ZERO),
    "1": UnitDef(1.0, DIM_ZERO),
    "unitless": UnitDef(1.0, DIM_ZERO),
    "dimensionless": UnitDef(1.0, DIM_ZERO),
    "ratio": UnitDef(1.0, DIM_ZERO),
    "count": UnitDef(1.0, DIM_ZERO),
    "ea": UnitDef(1.0, DIM_ZERO),
    "pct": UnitDef(0.01, DIM_ZERO),
    "%": UnitDef(0.01, DIM_ZERO),
    "percent": UnitDef(0.01, DIM_ZERO),
    "usd": UnitDef(1.0, DIM_ZERO),
    "$": UnitDef(1.0, DIM_ZERO),
    "rad": UnitDef(1.0, DIM_ZERO),
    "deg": UnitDef(3.141592653589793 / 180.0, DIM_ZERO),
    # Length (L=1)
    "m": UnitDef(1.0, (0, 1, 0, 0, 0)),
    "mm": UnitDef(1e-3, (0, 1, 0, 0, 0)),
    "cm": UnitDef(1e-2, (0, 1, 0, 0, 0)),
    "km": UnitDef(1e3, (0, 1, 0, 0, 0)),
    "in": UnitDef(0.0254, (0, 1, 0, 0, 0)),
    "inch": UnitDef(0.0254, (0, 1, 0, 0, 0)),
    "inches": UnitDef(0.0254, (0, 1, 0, 0, 0)),
    "ft": UnitDef(0.3048, (0, 1, 0, 0, 0)),
    "yd": UnitDef(0.9144, (0, 1, 0, 0, 0)),
    "kft": UnitDef(304.8, (0, 1, 0, 0, 0)),
    "mi": UnitDef(1609.344, (0, 1, 0, 0, 0)),
    # Area / Section modulus / Moment of inertia shortcuts
    "acre": UnitDef(4046.8564224, (0, 2, 0, 0, 0)),
    "hectare": UnitDef(10000.0, (0, 2, 0, 0, 0)),
    # Volume shortcuts
    "l": UnitDef(1e-3, (0, 3, 0, 0, 0)),
    "liter": UnitDef(1e-3, (0, 3, 0, 0, 0)),
    "gal": UnitDef(0.003785411784, (0, 3, 0, 0, 0)),
    # Mass (M=1)
    "kg": UnitDef(1.0, (1, 0, 0, 0, 0)),
    "g": UnitDef(1e-3, (1, 0, 0, 0, 0)),
    "t": UnitDef(1000.0, (1, 0, 0, 0, 0)),
    "tonne": UnitDef(1000.0, (1, 0, 0, 0, 0)),
    "lbm": UnitDef(0.45359237, (1, 0, 0, 0, 0)),
    # Time (T=1)
    "s": UnitDef(1.0, (0, 0, 1, 0, 0)),
    "sec": UnitDef(1.0, (0, 0, 1, 0, 0)),
    "ms": UnitDef(1e-3, (0, 0, 1, 0, 0)),
    "min": UnitDef(60.0, (0, 0, 1, 0, 0)),
    "h": UnitDef(3600.0, (0, 0, 1, 0, 0)),
    "hr": UnitDef(3600.0, (0, 0, 1, 0, 0)),
    "day": UnitDef(86400.0, (0, 0, 1, 0, 0)),
    "yr": UnitDef(365.25 * 86400.0, (0, 0, 1, 0, 0)),
    # Force (M=1, L=1, T=-2)  1 lbf = 4.4482216152605 N
    "n": UnitDef(1.0, (1, 1, -2, 0, 0)),
    "kn": UnitDef(1e3, (1, 1, -2, 0, 0)),
    "mn": UnitDef(1e6, (1, 1, -2, 0, 0)),
    "lbf": UnitDef(4.4482216152605, (1, 1, -2, 0, 0)),
    "lb": UnitDef(4.4482216152605, (1, 1, -2, 0, 0)),
    "kip": UnitDef(4448.2216152605, (1, 1, -2, 0, 0)),
    "kips": UnitDef(4448.2216152605, (1, 1, -2, 0, 0)),
    "tonf": UnitDef(8896.443230521, (1, 1, -2, 0, 0)),
    # Line load shortcuts (Force / Length = M=1, L=0, T=-2)
    "plf": UnitDef(4.4482216152605 / 0.3048, (1, 0, -2, 0, 0)),
    "klf": UnitDef(4448.2216152605 / 0.3048, (1, 0, -2, 0, 0)),
    # Pressure / Stress (M=1, L=-1, T=-2)
    "pa": UnitDef(1.0, (1, -1, -2, 0, 0)),
    "kpa": UnitDef(1e3, (1, -1, -2, 0, 0)),
    "mpa": UnitDef(1e6, (1, -1, -2, 0, 0)),
    "gpa": UnitDef(1e9, (1, -1, -2, 0, 0)),
    "bar": UnitDef(1e5, (1, -1, -2, 0, 0)),
    "psi": UnitDef(6894.757293168361, (1, -1, -2, 0, 0)),
    "psia": UnitDef(6894.757293168361, (1, -1, -2, 0, 0), pressure_datum="absolute"),
    "psig": UnitDef(6894.757293168361, (1, -1, -2, 0, 0), offset_to_si=101325.0, pressure_datum="gauge"),
    "kpaa": UnitDef(1e3, (1, -1, -2, 0, 0), pressure_datum="absolute"),
    "kpag": UnitDef(1e3, (1, -1, -2, 0, 0), offset_to_si=101325.0, pressure_datum="gauge"),
    "ksi": UnitDef(6894757.293168361, (1, -1, -2, 0, 0)),
    "psf": UnitDef(47.88025898033584, (1, -1, -2, 0, 0)),
    "ksf": UnitDef(47880.25898033584, (1, -1, -2, 0, 0)),
    "inwg": UnitDef(249.08891, (1, -1, -2, 0, 0)),
    "in_wg": UnitDef(249.08891, (1, -1, -2, 0, 0)),
    "ft_h2o": UnitDef(2989.06692, (1, -1, -2, 0, 0)),
    # Energy / Work (M=1, L=2, T=-2)
    "j": UnitDef(1.0, (1, 2, -2, 0, 0)),
    "kj": UnitDef(1e3, (1, 2, -2, 0, 0)),
    "mj": UnitDef(1e6, (1, 2, -2, 0, 0)),
    "wh": UnitDef(3600.0, (1, 2, -2, 0, 0)),
    "kwh": UnitDef(3.6e6, (1, 2, -2, 0, 0)),
    "mwh": UnitDef(3.6e9, (1, 2, -2, 0, 0)),
    "btu": UnitDef(1055.05585262, (1, 2, -2, 0, 0)),
    "kbtu": UnitDef(1055055.85262, (1, 2, -2, 0, 0)),
    "mmbtu": UnitDef(1055055852.62, (1, 2, -2, 0, 0)),
    # Power (M=1, L=2, T=-3)
    "w": UnitDef(1.0, (1, 2, -3, 0, 0)),
    "kw": UnitDef(1e3, (1, 2, -3, 0, 0)),
    "mw": UnitDef(1e6, (1, 2, -3, 0, 0)),
    "va": UnitDef(1.0, (1, 2, -3, 0, 0)),
    "kva": UnitDef(1e3, (1, 2, -3, 0, 0)),
    "mva": UnitDef(1e6, (1, 2, -3, 0, 0)),
    "hp": UnitDef(745.6998715822702, (1, 2, -3, 0, 0)),
    "ton_ref": UnitDef(3516.8528420667, (1, 2, -3, 0, 0)),
    "tons": UnitDef(3516.8528420667, (1, 2, -3, 0, 0)),
    "btuh": UnitDef(1055.05585262 / 3600.0, (1, 2, -3, 0, 0)),
    "mbh": UnitDef(1055055.85262 / 3600.0, (1, 2, -3, 0, 0)),
    # Volumetric flow shortcuts (L=3, T=-1)
    "cfm": UnitDef(0.3048**3 / 60.0, (0, 3, -1, 0, 0)),
    "cfs": UnitDef(0.3048**3, (0, 3, -1, 0, 0)),
    "gpm": UnitDef(0.003785411784 / 60.0, (0, 3, -1, 0, 0)),
    "lps": UnitDef(1e-3, (0, 3, -1, 0, 0)),
    # Electrical (I=1, etc.)
    "a": UnitDef(1.0, (0, 0, 0, 1, 0)),
    "amp": UnitDef(1.0, (0, 0, 0, 1, 0)),
    "amps": UnitDef(1.0, (0, 0, 0, 1, 0)),
    "ka": UnitDef(1e3, (0, 0, 0, 1, 0)),
    "ma": UnitDef(1e-3, (0, 0, 0, 1, 0)),
    # Voltage: W / A = M=1, L=2, T=-3, I=-1
    "v": UnitDef(1.0, (1, 2, -3, -1, 0)),
    "kv": UnitDef(1e3, (1, 2, -3, -1, 0)),
    "mv_elec": UnitDef(1e-3, (1, 2, -3, -1, 0)),
    # Resistance / Impedance: V / A = M=1, L=2, T=-3, I=-2
    "ohm": UnitDef(1.0, (1, 2, -3, -2, 0)),
    "ohms": UnitDef(1.0, (1, 2, -3, -2, 0)),
    "mohm": UnitDef(1e-3, (1, 2, -3, -2, 0)),
    "kohm": UnitDef(1e3, (1, 2, -3, -2, 0)),
    # Temperature (Theta=1) - distinguish absolute vs delta!
    "k": UnitDef(1.0, (0, 0, 0, 0, 1), offset_to_si=0.0, is_delta_temp=False),
    "deltak": UnitDef(1.0, (0, 0, 0, 0, 1), offset_to_si=0.0, is_delta_temp=True),
    "dk": UnitDef(1.0, (0, 0, 0, 0, 1), offset_to_si=0.0, is_delta_temp=True),
    "degc": UnitDef(1.0, (0, 0, 0, 0, 1), offset_to_si=273.15, is_delta_temp=False),
    "c": UnitDef(1.0, (0, 0, 0, 0, 1), offset_to_si=273.15, is_delta_temp=False),
    "deltac": UnitDef(1.0, (0, 0, 0, 0, 1), offset_to_si=0.0, is_delta_temp=True),
    "dc": UnitDef(1.0, (0, 0, 0, 0, 1), offset_to_si=0.0, is_delta_temp=True),
    "degf": UnitDef(5.0 / 9.0, (0, 0, 0, 0, 1), offset_to_si=273.15 - (32.0 * 5.0 / 9.0), is_delta_temp=False),
    "f": UnitDef(5.0 / 9.0, (0, 0, 0, 0, 1), offset_to_si=273.15 - (32.0 * 5.0 / 9.0), is_delta_temp=False),
    "deltaf": UnitDef(5.0 / 9.0, (0, 0, 0, 0, 1), offset_to_si=0.0, is_delta_temp=True),
    "df": UnitDef(5.0 / 9.0, (0, 0, 0, 0, 1), offset_to_si=0.0, is_delta_temp=True),
    "degr": UnitDef(5.0 / 9.0, (0, 0, 0, 0, 1), offset_to_si=0.0, is_delta_temp=False),
}

_ALIASES: dict[str, str] = {
    "°c": "degc",
    "°f": "degf",
    "Δf": "deltaf",
    "Δc": "deltac",
    "Δk": "deltak",
    "δf": "deltaf",
    "δc": "deltac",
    "btu/hr": "btuh",
    "btu/h": "btuh",
    "kbtu/h": "mbh",
    "kbtu/hr": "mbh",
    "ft-kips": "kip*ft",
    "kip-ft": "kip*ft",
    "kips-ft": "kip*ft",
    "kip-in": "kip*in",
    "ft-lbf": "lbf*ft",
    "ft-lb": "lbf*ft",
    "lbf-ft": "lbf*ft",
    "in-lb": "lbf*in",
    "in-lbf": "lbf*in",
    "kn-m": "kn*m",
    "kn·m": "kn*m",
    "n-m": "n*m",
    "n·m": "n*m",
    "lb/ft2": "psf",
    "lbf/ft2": "psf",
    "lb/ft^2": "psf",
    "lbf/ft^2": "psf",
    "lb/in2": "psi",
    "lbf/in2": "psi",
    "kips/in2": "ksi",
    "kip/in2": "ksi",
    "kips/ft": "klf",
    "kip/ft": "klf",
    "lb/ft": "plf",
    "lbf/ft": "plf",
    "gal/min": "gpm",
    "ft3/min": "cfm",
    "ft3/s": "cfs",
    "ohm/1000ft": "ohm/kft",
    "ohms/1000ft": "ohm/kft",
    "ohms/kft": "ohm/kft",
    "ohm/km": "ohm/km",
    "ω": "ohm",
    "mω": "mohm",
    "kω": "kohm",
}


def _dim_add(a: DimVec, b: DimVec, sign: int = 1) -> DimVec:
    return (
        a[0] + sign * b[0],
        a[1] + sign * b[1],
        a[2] + sign * b[2],
        a[3] + sign * b[3],
        a[4] + sign * b[4],
    )


def _dim_mul(a: DimVec, exp: int) -> DimVec:
    return (a[0] * exp, a[1] * exp, a[2] * exp, a[3] * exp, a[4] * exp)


def normalize_unit_str(unit_str: str) -> str:
    """Normalizes common engineering unit notations into parser-ready form."""
    s = unit_str.strip()
    if not s:
        return ""
    low = s.lower()
    if low in _ALIASES:
        return _ALIASES[low]
    # Replace unicode superscripts / middle dots / spaces
    s = (
        s.replace("²", "^2")
        .replace("³", "^3")
        .replace("⁴", "^4")
        .replace("·", "*")
        .replace("°C", "degC")
        .replace("°F", "degF")
        .replace("ΔF", "deltaF")
        .replace("ΔC", "deltaC")
        .replace("ΔK", "deltaK")
        .replace("Ω", "ohm")
    )
    # Handle hyphenated torque/moment only when whole string matches known tokens
    s_low = s.lower().strip()
    if s_low in _ALIASES:
        return _ALIASES[s_low]
    # Expand shorthand suffixes like ft2 -> ft^2, in4 -> in^4, m3 -> m^3
    s = re.sub(r"\b([a-zA-Z]+)([234])\b", r"\1^\2", s)
    return s


def parse_unit(unit_str: str) -> UnitDef:
    """Parses a compound unit expression (e.g. `kips/ft`, `in^4`, `BTU/(h*ft^2*deltaF)`)."""
    norm = normalize_unit_str(unit_str)
    if norm == "":
        return _BASE_UNITS[""]
    low = norm.lower()
    if low in _BASE_UNITS:
        return _BASE_UNITS[low]

    # Simple single-fraction / product parser respecting parentheses around denominator
    # Convert `A/(B*C)` to numerator/denominator factor lists
    tokens = re.findall(r"[A-Za-z_%$]+(?:\^-?\d+)?|[*/()]", norm)
    if not tokens:
        raise UnitConversionError(f"Unrecognized unit expression: {unit_str!r}")

    scale = 1.0
    dim = DIM_ZERO
    mode_stack = [1]  # +1 multiply, -1 divide
    pending_div = False

    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok == "*":
            pending_div = False
            i += 1
            continue
        if tok == "/":
            pending_div = True
            i += 1
            continue
        if tok == "(":
            current_sign = mode_stack[-1] * (-1 if pending_div else 1)
            mode_stack.append(current_sign)
            pending_div = False
            i += 1
            continue
        if tok == ")":
            if len(mode_stack) > 1:
                mode_stack.pop()
            pending_div = False
            i += 1
            continue

        sign = mode_stack[-1] * (-1 if pending_div else 1)
        pending_div = False

        if "^" in tok:
            base_name, exp_str = tok.split("^", 1)
            exp = int(exp_str)
        else:
            base_name, exp = tok, 1

        base_key = base_name.lower()
        if base_key in _ALIASES:
            # Recurse if alias is compound
            sub = parse_unit(_ALIASES[base_key])
            scale *= sub.scale ** (sign * exp)
            dim = _dim_add(dim, _dim_mul(sub.dim, exp), sign=sign)
        elif base_key in _BASE_UNITS:
            u = _BASE_UNITS[base_key]
            if u.offset_to_si != 0.0 and (len(tokens) > 1 or exp != 1):
                raise UnitConversionError(
                    f"Affine unit {base_name!r} cannot appear in compound expression {unit_str!r}; use delta unit (e.g. deltaF/deltaC)"
                )
            scale *= u.scale ** (sign * exp)
            dim = _dim_add(dim, _dim_mul(u.dim, exp), sign=sign)
        else:
            raise UnitConversionError(f"Unknown unit token {base_name!r} in {unit_str!r}")
        i += 1

    return UnitDef(scale=scale, dim=dim)


def format_dim(dim: DimVec) -> str:
    """Formats a dimensional vector into human-readable `[M^a L^b T^c I^d Theta^e]`."""
    names = ("M", "L", "T", "I", "Theta")
    parts = []
    for name, exp in zip(names, dim):
        if exp == 1:
            parts.append(name)
        elif exp != 0:
            parts.append(f"{name}^{exp}")
    return "dimensionless" if not parts else " * ".join(parts)


def convert_value(
    value: float,
    from_unit: str,
    to_unit: str,
    *,
    temperature_mode: str = "unspecified",
    pressure_mode: str = "unspecified",
) -> float:
    """Converts `value` from `from_unit` to `to_unit`, enforcing dimensions & affine conventions."""
    u_from = parse_unit(from_unit)
    u_to = parse_unit(to_unit)

    if u_from.dim != u_to.dim:
        hint = _unit_trap_hint(from_unit, to_unit, u_from.dim, u_to.dim)
        raise UnitConversionError(
            f"Dimensional mismatch: {from_unit!r} [{format_dim(u_from.dim)}] vs "
            f"{to_unit!r} [{format_dim(u_to.dim)}]{hint}"
        )

    # Temperature delta vs absolute safeguard
    if u_from.dim == (0, 0, 0, 0, 1):
        if temperature_mode == "delta" or u_from.is_delta_temp or u_to.is_delta_temp:
            # Delta temperature conversion uses scale ratio only (no +273.15 / +32 offset)
            return value * (u_from.scale / u_to.scale)
        # Absolute temperature conversion uses affine offset
        si_val = value * u_from.scale + u_from.offset_to_si
        return (si_val - u_to.offset_to_si) / u_to.scale

    # Pressure gauge vs absolute safeguard
    if u_from.pressure_datum and u_to.pressure_datum and u_from.pressure_datum != u_to.pressure_datum:
        si_val = value * u_from.scale + u_from.offset_to_si
        return (si_val - u_to.offset_to_si) / u_to.scale

    if pressure_mode == "gauge" and u_to.pressure_datum == "absolute" and not u_from.pressure_datum:
        si_val = value * u_from.scale + 101325.0
        return (si_val - u_to.offset_to_si) / u_to.scale

    si_val = value * u_from.scale + u_from.offset_to_si
    return (si_val - u_to.offset_to_si) / u_to.scale


def _unit_trap_hint(from_u: str, to_u: str, d1: DimVec, d2: DimVec) -> str:
    if d1 == (0, 1, 0, 0, 0) and d2 == (0, 1, 0, 0, 0):
        return ""
    diff = _dim_add(d1, d2, sign=-1)
    if diff == (0, 1, 0, 0, 0) or diff == (0, -1, 0, 0, 0):
        return " (possible length factor error, e.g. missing *12 in/ft or line-load vs point-load)"
    if diff == (0, 0, 1, 0, 0) or diff == (0, 0, -1, 0, 0):
        return " (possible energy vs power or flow-rate time-base mismatch, e.g. BTU vs BTU/h or gal vs GPM)"
    return ""


def units_compatible(u1: str, u2: str) -> bool:
    """Returns True if two unit strings share the exact same physical dimension."""
    try:
        return parse_unit(u1).dim == parse_unit(u2).dim
    except UnitConversionError:
        return False


def detect_common_scale_error(observed: float, expected: float) -> str | None:
    """Diagnoses classic factor-of-12, factor-of-1000, or radius/diameter slips."""
    if expected == 0 or observed == 0:
        return None
    ratio = observed / expected
    candidates = [
        (12.0, "factor-of-12 in/ft conversion slip (observed = 12 * expected)"),
        (1.0 / 12.0, "factor-of-12 ft/in conversion slip (observed = expected / 12)"),
        (144.0, "factor-of-144 in^2/ft^2 conversion slip"),
        (1.0 / 144.0, "factor-of-144 ft^2/in^2 conversion slip"),
        (1000.0, "factor-of-1000 prefix error (e.g. W vs kW or lbf vs kips)"),
        (1e-3, "factor-of-1000 prefix error (e.g. kW vs W or kips vs lbf)"),
        (2.0, "factor-of-2 radius vs diameter or two-sided/single-sided slip"),
        (0.5, "factor-of-0.5 diameter vs radius slip"),
        (1.7320508075688772, "missing sqrt(3) factor in 3-phase power/voltage calculation"),
        (1.0 / 1.7320508075688772, "extra/missing 1/sqrt(3) line-to-neutral vs line-to-line factor"),
        (3.6, "m/s vs km/h or J vs Wh 3.6 factor slip"),
    ]
    for target, note in candidates:
        if abs(ratio - target) / target <= 0.025:
            return note
    return None
