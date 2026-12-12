"""Registry mapping iRacing CarPath / CarID identifiers to Car Profile Adapters."""

from __future__ import annotations

from typing import Any

from .base import CanonicalGT3Setup, CarProfileAdapter, parse_numeric
from .ford_mustang_gt3 import FordMustangGT3Adapter
from .nascar_nextgen import (
    NascarChevyCamaroNextGenAdapter,
    NascarFordMustangNextGenAdapter,
    NascarToyotaCamryNextGenAdapter,
)


class GenericGT3FallbackAdapter(FordMustangGT3Adapter):
    """Best-effort GT3 fallback adapter when a car lacks a dedicated profile yet."""

    car_path = "generic_gt3"
    car_id = None
    display_name = "Generic GT3 (Fallback Profile)"

    def extract_setup(
        self,
        car_setup: dict[str, Any],
        driver_info: dict[str, Any] | None = None,
        live_brake_bias_pct: float | None = None,
    ) -> CanonicalGT3Setup:
        chassis = car_setup.get("Chassis") or {}
        front = chassis.get("Front") or chassis.get("FrontBrakesLights") or {}
        rear = chassis.get("Rear") or {}
        in_car = chassis.get("InCarAdjustments") or chassis.get("InCarDials") or front
        tires_aero = car_setup.get("TiresAero") or {}
        aero = tires_aero.get("AeroSettings") or tires_aero.get("AeroBalanceCalc") or rear

        lf = chassis.get("LeftFront") or {}
        rf = chassis.get("RightFront") or {}
        lr = chassis.get("LeftRear") or {}
        rr = chassis.get("RightRear") or {}

        normalized = {
            "TiresAero": tires_aero,
            "Chassis": {
                "FrontBrakesLights": {
                    "ArbBlades": front.get("ArbBlades") or front.get("ArbSetting"),
                    "CenterFrontSplitterHeight": front.get("CenterFrontSplitterHeight"),
                    "TotalToeIn": front.get("TotalToeIn"),
                },
                "Rear": {
                    "RarbBlades": rear.get("RarbBlades") or rear.get("ArbBlades") or rear.get("ArbSetting"),
                    "RearWingAngle": rear.get("RearWingAngle") or aero.get("RearWingAngle") or aero.get("WingSetting"),
                    "FuelLevel": rear.get("FuelLevel"),
                },
                "LeftFront": lf,
                "RightFront": rf,
                "LeftRear": lr,
                "RightRear": rr,
                "InCarAdjustments": {
                    "BrakePressureBias": in_car.get("BrakePressureBias") or parse_numeric(front.get("BrakePressureBias")),
                    "AbsSetting": in_car.get("AbsSetting"),
                    "TcSetting": in_car.get("TcSetting"),
                    "ThrottleShapeSetting": in_car.get("ThrottleShapeSetting"),
                },
                "GearsDifferential": chassis.get("GearsDifferential") or {"DiffPreload": rear.get("DiffPreload")},
            },
            "Dampers": car_setup.get("Dampers") or {},
        }
        setup = super().extract_setup(normalized, driver_info=driver_info, live_brake_bias_pct=live_brake_bias_pct)
        return setup


_chevy_nextgen = NascarChevyCamaroNextGenAdapter()
_ford_nextgen = NascarFordMustangNextGenAdapter()
_toyota_nextgen = NascarToyotaCamryNextGenAdapter()

_ADAPTERS: list[CarProfileAdapter] = [
    FordMustangGT3Adapter(),
    _chevy_nextgen,
    _ford_nextgen,
    _toyota_nextgen,
]

_BY_PATH: dict[str, CarProfileAdapter] = {a.car_path.lower(): a for a in _ADAPTERS}
_ALIASES: dict[str, CarProfileAdapter] = {
    "stockcars chevycamarozl12024": _chevy_nextgen,
    "stockcars fordmustang2024": _ford_nextgen,
    "stockcars fordmustangdarkhorse2024": _ford_nextgen,
    "stockcars toyotacamry2024": _toyota_nextgen,
    "stockcars toyotacamryxse2024": _toyota_nextgen,
}
_BY_ID: dict[int, CarProfileAdapter] = {a.car_id: a for a in _ADAPTERS if a.car_id is not None}
_FALLBACK = GenericGT3FallbackAdapter()


def _resolve_nextgen_alias(car_path: str | None) -> CarProfileAdapter | None:
    if not car_path:
        return None
    low = car_path.strip().lower()
    if low in _BY_PATH:
        return _BY_PATH[low]
    if low in _ALIASES:
        return _ALIASES[low]
    # Match Cup Next Gen naming patterns (stockcars <make>...2022..2029) without matching Gen6 (stockcars2), Xfinity, or Trucks
    if low.startswith("stockcars ") and any(yr in low for yr in ("2022", "2023", "2024", "2025", "2026", "2027")):
        if "ford" in low or "mustang" in low:
            return _ford_nextgen
        if "toyota" in low or "camry" in low:
            return _toyota_nextgen
        return _chevy_nextgen
    return None


def has_dedicated_adapter(car_path: str | None = None, car_id: int | None = None) -> bool:
    """Return True when Tenths has a dedicated physics & setup profile for this car."""
    if _resolve_nextgen_alias(car_path) is not None:
        return True
    if car_id is not None and car_id in _BY_ID:
        return True
    return False


def get_car_adapter(car_path: str | None = None, car_id: int | None = None) -> CarProfileAdapter:
    """Return the matching CarProfileAdapter, falling back cleanly for unknown GT3 cars."""
    resolved = _resolve_nextgen_alias(car_path)
    if resolved is not None:
        return resolved
    if car_id is not None and car_id in _BY_ID:
        return _BY_ID[car_id]
    return _FALLBACK


def list_car_adapters() -> list[CarProfileAdapter]:
    """Return all registered Car Profile Adapters."""
    return list(_ADAPTERS)


_NASCAR_TOKENS = (
    "stockcars",
    "trucks",
    "xfinity",
    "arca",
    "nascar",
    "latemodel",
    "streetstock",
    "legends",
    "modified",
)
_DIRT_OVAL_TOKENS = ("dirt", "sprint", "midget", "ump")
_GT3_TOKENS = (
    "gt3",
    "mustanggt3",
    "porsche992rgt3",
    "ferrari296",
    "bmwm4gt3",
    "mclaren720s",
    "corvettez06gt3",
    "huracangt3",
    "nsxgt3",
    "amvantagegt3",
    "mercedesamggt3",
)
_PROTOTYPE_TOKENS = ("gtp", "lmp2", "lmp3", "hpd", "p217", "963", "499p", "arx", "vseriesr")
_GT4_TOURING_TOKENS = ("gt4", "tcr", "porsche992cup", "mx5", "gr86", "cliocup", "fr500s", "touring")
_OPEN_WHEEL_TOKENS = (
    "formula",
    "f1",
    "f3",
    "f4",
    "ir18",
    "indy",
    "dallara",
    "superformula",
    "ff1600",
    "vee",
    "skipbarber",
    "usf2000",
    "pm18",
)


def infer_car_group(
    car_path: str | None,
    car_name: str | None = None,
    discipline: str | None = None,
) -> tuple[str, str]:
    """Classify an iRacing car into a friendly car group (key, label) for scoped telemetry layouts."""
    haystack = f"{car_path or ''} {car_name or ''}".lower()
    compact = haystack.replace(" ", "").replace("_", "").replace("-", "")

    if discipline == "nascar_nextgen" or any(tok in haystack or tok in compact for tok in _NASCAR_TOKENS):
        if any(tok in haystack or tok in compact for tok in _DIRT_OVAL_TOKENS):
            return ("dirt_oval", "Dirt Oval")
        return ("nascar", "NASCAR / Stock Cars")
    if any(tok in haystack or tok in compact for tok in _DIRT_OVAL_TOKENS):
        return ("dirt_oval", "Dirt Oval")
    if discipline == "gt3" or any(tok in haystack or tok in compact for tok in _GT3_TOKENS):
        return ("gt3", "GT3")
    if any(tok in haystack or tok in compact for tok in _PROTOTYPE_TOKENS):
        return ("prototype", "Prototypes (GTP / LMP)")
    if any(tok in haystack or tok in compact for tok in _GT4_TOURING_TOKENS):
        return ("gt4_touring", "GT4 / Touring / Cup")
    if any(tok in haystack or tok in compact for tok in _OPEN_WHEEL_TOKENS):
        return ("open_wheel", "Open Wheel / Formula")
    return ("other", "Other Cars")
