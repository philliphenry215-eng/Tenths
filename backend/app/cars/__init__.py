"""GT3 Car Profile Adapters and Setup Coach registry."""

from .base import (
    CanonicalGT3Setup,
    CarPhysicalPriors,
    CarProfileAdapter,
    SetupDiffItem,
    SetupParameterSpec,
    parse_numeric,
)
from .ford_mustang_gt3 import FordMustangGT3Adapter
from .registry import get_car_adapter, has_dedicated_adapter, list_car_adapters

__all__ = [
    "CanonicalGT3Setup",
    "CarPhysicalPriors",
    "CarProfileAdapter",
    "SetupDiffItem",
    "SetupParameterSpec",
    "parse_numeric",
    "FordMustangGT3Adapter",
    "get_car_adapter",
    "has_dedicated_adapter",
    "list_car_adapters",
]
