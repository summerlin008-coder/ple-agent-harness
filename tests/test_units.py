"""Tests for deterministic dimensional algebra, unit conversions, and trap diagnosis."""

import math

import pytest

from ple_checkable.units import (
    UnitConversionError,
    convert_value,
    detect_common_scale_error,
    format_dim,
    parse_unit,
    units_compatible,
)


def test_length_area_moment_conversions():
    assert math.isclose(convert_value(12.0, "in", "ft"), 1.0, rel_tol=1e-9)
    assert math.isclose(convert_value(1.0, "ft^2", "in^2"), 144.0, rel_tol=1e-9)
    assert math.isclose(convert_value(100.0, "kip*ft", "kip*in"), 1200.0, rel_tol=1e-9)
    assert math.isclose(convert_value(1.0, "klf", "plf"), 1000.0, rel_tol=1e-9)


def test_power_thermal_flow_conversions():
    # 1 kW = 3412.1416 BTU/h
    btuh = convert_value(1.0, "kW", "BTU/h")
    assert 3410.0 < btuh < 3415.0
    assert math.isclose(convert_value(60.0, "gal/min", "gal/s"), 1.0, rel_tol=1e-9)
    assert math.isclose(convert_value(100.0, "kVA", "VA"), 100000.0, rel_tol=1e-9)


def test_temperature_absolute_vs_delta_safeguard():
    # Absolute: 68 degF == 20 degC == 293.15 K
    assert math.isclose(convert_value(68.0, "degF", "degC"), 20.0, abs_tol=1e-6)
    assert math.isclose(convert_value(20.0, "degC", "K"), 293.15, abs_tol=1e-6)
    # Delta: 18 deltaF == 10 deltaC == 10 deltaK (NO +32 or +273.15 offset!)
    assert math.isclose(convert_value(18.0, "deltaF", "deltaC"), 10.0, abs_tol=1e-6)
    assert math.isclose(
        convert_value(12.0, "degF", "degC", temperature_mode="delta"),
        12.0 * 5.0 / 9.0,
        abs_tol=1e-6,
    )


def test_pressure_gauge_vs_absolute():
    psia = convert_value(0.0, "psig", "psia")
    assert math.isclose(psia, 14.695948775, abs_tol=1e-4)
    kpaa = convert_value(100.0, "kPag", "kPaa")
    assert math.isclose(kpaa, 201.325, abs_tol=1e-3)


def test_dimensional_mismatch_raises_with_hint():
    assert not units_compatible("kips", "kip*ft")
    with pytest.raises(UnitConversionError) as exc_info:
        convert_value(50.0, "kips", "kip*ft")
    assert "Dimensional mismatch" in str(exc_info.value)
    assert "length factor" in str(exc_info.value)


def test_scale_error_diagnostics():
    assert "factor-of-12" in (detect_common_scale_error(2188.8 / 12.0, 2188.8) or "")
    assert "factor-of-1000" in (detect_common_scale_error(480000.0, 480.0) or "")
    assert "sqrt(3)" in (detect_common_scale_error(270.63 * 1.73205, 270.63) or "")
    assert "radius vs diameter" in (detect_common_scale_error(36.0, 18.0) or "")
    assert "dim" not in format_dim(parse_unit("kips").dim)


def test_case_sensitive_si_prefixes_and_strict_parser_guards():
    assert math.isclose(convert_value(1.0, "MW", "W"), 1e6, rel_tol=1e-9)
    assert math.isclose(convert_value(1.0, "mW", "W"), 1e-3, rel_tol=1e-9)
    assert math.isclose(convert_value(1.0, "MHz", "Hz"), 1e6, rel_tol=1e-9)
    assert math.isclose(convert_value(1.0, "MPa", "kPa"), 1000.0, rel_tol=1e-9)

    for bad_unit in ("m/(s", "m/s ???", "m*/s", "()"):
        with pytest.raises(UnitConversionError):
            parse_unit(bad_unit)

    # Mixed absolute vs delta temperature must fail unless temperature_mode is explicit
    with pytest.raises(UnitConversionError):
        convert_value(68.0, "degF", "deltaC")
    with pytest.raises(UnitConversionError):
        convert_value(68.0, "degF", "deltaC", temperature_mode="absolute")

    # Case-sensitive unicode ohm prefixes: MΩ != mΩ
    assert math.isclose(convert_value(1.0, "MΩ", "ohm"), 1e6, rel_tol=1e-9)
    assert math.isclose(convert_value(1.0, "mΩ", "ohm"), 1e-3, rel_tol=1e-9)

    # Earthwork bank vs compacted yards cannot convert 1:1 without shrink/swell
    with pytest.raises(UnitConversionError):
        convert_value(100.0, "BCY", "CCY")
