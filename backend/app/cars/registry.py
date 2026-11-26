"""Registry mapping iRacing CarPath / CarID identifiers to Car Profile Adapters."""

from __future__ import annotations

from typing import Any

from .base import CanonicalGT3Setup, CarProfileAdapter, parse_numeric
from .ford_mustang_gt3 import FordMustangGT3Adapter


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


_ADAPTERS: list[CarProfileAdapter] = [
    FordMustangGT3Adapter(),
]

_BY_PATH: dict[str, CarProfileAdapter] = {a.car_path.lower(): a for a in _ADAPTERS}
_BY_ID: dict[int, CarProfileAdapter] = {a.car_id: a for a in _ADAPTERS if a.car_id is not None}
_FALLBACK = GenericGT3FallbackAdapter()


def has_dedicated_adapter(car_path: str | None = None, car_id: int | None = None) -> bool:
    """Return True when Tenths has a dedicated physics & setup profile for this car."""
    if car_path and car_path.lower() in _BY_PATH:
        return True
    if car_id is not None and car_id in _BY_ID:
        return True
    return False


def get_car_adapter(car_path: str | None = None, car_id: int | None = None) -> CarProfileAdapter:
    """Return the matching CarProfileAdapter, falling back cleanly for unknown GT3 cars."""
    if car_path and car_path.lower() in _BY_PATH:
        return _BY_PATH[car_path.lower()]
    if car_id is not None and car_id in _BY_ID:
        return _BY_ID[car_id]
    return _FALLBACK


def list_car_adapters() -> list[CarProfileAdapter]:
    """Return all registered Car Profile Adapters."""
    return list(_ADAPTERS)
