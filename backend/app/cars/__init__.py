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
from .nascar_nextgen import (
    NascarChevyCamaroNextGenAdapter,
    NascarFordMustangNextGenAdapter,
    NascarNextGenAdapter,
    NascarToyotaCamryNextGenAdapter,
)
from .registry import get_car_adapter, has_dedicated_adapter, infer_car_group, list_car_adapters

__all__ = [
    "CanonicalGT3Setup",
    "CarPhysicalPriors",
    "CarProfileAdapter",
    "SetupDiffItem",
    "SetupParameterSpec",
    "parse_numeric",
    "FordMustangGT3Adapter",
    "NascarNextGenAdapter",
    "NascarChevyCamaroNextGenAdapter",
    "NascarFordMustangNextGenAdapter",
    "NascarToyotaCamryNextGenAdapter",
    "get_car_adapter",
    "has_dedicated_adapter",
    "infer_car_group",
    "list_car_adapters",
]
