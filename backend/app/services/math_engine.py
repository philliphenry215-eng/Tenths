"""Safe 60Hz AST-sandboxed telemetry math engine and Built-In Racing Math Pack."""

from __future__ import annotations

import ast
import math
import re
from dataclasses import dataclass
from typing import Any

import numpy as np

_IF_CALL_RE = re.compile(r"\bif\s*\(", flags=re.IGNORECASE)


class MathFormulaError(ValueError):
    """Raised when a math channel formula has invalid syntax or disallowed operations."""


@dataclass(frozen=True)
class BuiltinMathChannel:
    """Definition for a built-in pre-configured racing math channel."""

    channel_key: str
    name: str
    formula: str
    unit: str
    description: str
    is_discrete: bool = False


BUILTIN_MATH_CHANNELS: tuple[BuiltinMathChannel, ...] = (
    BuiltinMathChannel(
        channel_key="Math_AeroRake",
        name="Aero Rake",
        formula="((LRrideHeight + RRrideHeight) / 2 - (LFrideHeight + RFrideHeight) / 2) * 1000",
        unit="mm",
        description="Rear average ride height minus front average ride height (positive = nose down rake).",
    ),
    BuiltinMathChannel(
        channel_key="Math_FrontAvgRH",
        name="Front Avg Ride Height",
        formula="avg(LFrideHeight, RFrideHeight) * 1000",
        unit="mm",
        description="Average of Left Front and Right Front ride height sensors.",
    ),
    BuiltinMathChannel(
        channel_key="Math_RearAvgRH",
        name="Rear Avg Ride Height",
        formula="avg(LRrideHeight, RRrideHeight) * 1000",
        unit="mm",
        description="Average of Left Rear and Right Rear ride height sensors.",
    ),
    BuiltinMathChannel(
        channel_key="Math_FrontRoll",
        name="Front Body Roll",
        formula="(LFrideHeight - RFrideHeight) * 1000",
        unit="mm",
        description="Left Front minus Right Front ride height (shows front roll & load transfer).",
    ),
    BuiltinMathChannel(
        channel_key="Math_RearRoll",
        name="Rear Body Roll",
        formula="(LRrideHeight - RRrideHeight) * 1000",
        unit="mm",
        description="Left Rear minus Right Rear ride height (shows rear roll & cross-weight behavior).",
    ),
    BuiltinMathChannel(
        channel_key="Math_CombinedG",
        name="Combined G-Force",
        formula="sqrt(LatAccel**2 + LongAccel**2) / g",
        unit="G",
        description="Total traction-circle G load combining cornering (Lat) and braking/accel (Long).",
    ),
    BuiltinMathChannel(
        channel_key="Math_OversteerIndex",
        name="Oversteer / Understeer Index",
        formula="smooth(deg(SteeringWheelAngle) / 14.0 - deg(YawRate * 2.7 / max(Speed, 8.0)), 0.12)",
        unit="deg",
        description="Positive = push/understeer; negative = loose/oversteer relative to wheel input.",
    ),
    BuiltinMathChannel(
        channel_key="Math_LFShockVel",
        name="LF Shock Velocity",
        formula="smooth(rate(LFshockDefl) * 1000, 0.08)",
        unit="mm/s",
        description="Left Front damper speed (+ = compression/bump, - = rebound).",
    ),
    BuiltinMathChannel(
        channel_key="Math_RFShockVel",
        name="RF Shock Velocity",
        formula="smooth(rate(RFshockDefl) * 1000, 0.08)",
        unit="mm/s",
        description="Right Front damper speed (+ = compression/bump, - = rebound).",
    ),
    BuiltinMathChannel(
        channel_key="Math_LRShockVel",
        name="LR Shock Velocity",
        formula="smooth(rate(LRshockDefl) * 1000, 0.08)",
        unit="mm/s",
        description="Left Rear damper speed (+ = compression/bump, - = rebound).",
    ),
    BuiltinMathChannel(
        channel_key="Math_RRShockVel",
        name="RR Shock Velocity",
        formula="smooth(rate(RRshockDefl) * 1000, 0.08)",
        unit="mm/s",
        description="Right Rear damper speed (+ = compression/bump, - = rebound).",
    ),
    BuiltinMathChannel(
        channel_key="Math_PedalOverlap",
        name="Pedal Overlap Flag",
        formula="if((Throttle > 0.05) and (Brake > 0.05), 1, 0)",
        unit="flag",
        description="1 when both Throttle (>5%) and Brake (>5%) are applied simultaneously.",
        is_discrete=True,
    ),
    BuiltinMathChannel(
        channel_key="Math_CoastingFlag",
        name="Coasting Flag",
        formula="if((Throttle < 0.03) and (Brake < 0.03) and (Speed > 12), 1, 0)",
        unit="flag",
        description="1 when off both pedals at speed (>43 km/h / 27 mph).",
        is_discrete=True,
    ),
)

BUILTIN_MATH_BY_KEY: dict[str, BuiltinMathChannel] = {
    ch.channel_key: ch for ch in BUILTIN_MATH_CHANNELS
}

_CONSTANTS: dict[str, float] = {
    "pi": math.pi,
    "g": 9.80665,
}

_ALLOWED_FUNCTIONS: frozenset[str] = frozenset(
    {
        "abs",
        "sqrt",
        "min",
        "max",
        "avg",
        "clamp",
        "clip",
        "sin",
        "cos",
        "atan2",
        "deg",
        "rad",
        "if",
        "where",
        "smooth",
        "rate",
        "deriv",
        "delta",
        "pct",
    }
)

_MAX_FORMULA_LEN = 500
_MAX_AST_NODES = 120

_ALLOWED_NODE_TYPES = (
    ast.Expression,
    ast.BinOp,
    ast.UnaryOp,
    ast.Compare,
    ast.BoolOp,
    ast.Call,
    ast.Name,
    ast.Constant,
    ast.Load,
    # Operators
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.Pow,
    ast.Mod,
    ast.UAdd,
    ast.USub,
    # Comparisons & booleans
    ast.Lt,
    ast.LtE,
    ast.Gt,
    ast.GtE,
    ast.Eq,
    ast.NotEq,
    ast.And,
    ast.Or,
)


def _validate_ast(formula: str) -> tuple[ast.Expression, list[str]]:
    clean = (formula or "").strip()
    if not clean:
        raise MathFormulaError("Formula cannot be empty.")
    if len(clean) > _MAX_FORMULA_LEN:
        raise MathFormulaError(f"Formula is too long (max {_MAX_FORMULA_LEN} characters).")

    # Rewrite user-friendly `if(cond, a, b)` calls to `where(cond, a, b)` so Python's AST parser accepts them
    parsed_src = _IF_CALL_RE.sub("where(", clean)

    try:
        tree = ast.parse(parsed_src, mode="eval")
    except SyntaxError as exc:
        raise MathFormulaError(f"Syntax error near character {exc.offset or 1}: {exc.msg}") from exc

    node_count = 0
    deps: list[str] = []
    seen_deps: set[str] = set()

    for node in ast.walk(tree):
        node_count += 1
        if node_count > _MAX_AST_NODES:
            raise MathFormulaError(f"Formula is too complex (max {_MAX_AST_NODES} operations).")
        if not isinstance(node, _ALLOWED_NODE_TYPES):
            raise MathFormulaError(
                f"Unsupported expression element: {type(node).__name__}. Use standard math, comparisons, and helper functions."
            )

        if isinstance(node, ast.Constant):
            if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
                raise MathFormulaError("Only numeric constants are allowed in formulas.")

        elif isinstance(node, ast.Call):
            if node.keywords:
                raise MathFormulaError("Keyword arguments are not supported in math functions.")
            if not isinstance(node.func, ast.Name):
                raise MathFormulaError("Only built-in math helper functions can be called.")
            fn_name = node.func.id
            if fn_name not in _ALLOWED_FUNCTIONS:
                raise MathFormulaError(
                    f"Unknown function '{fn_name}'. Allowed: {', '.join(sorted(_ALLOWED_FUNCTIONS))}."
                )

        elif isinstance(node, ast.Name):
            ident = node.id
            if ident.startswith("_"):
                raise MathFormulaError(f"Invalid identifier '{ident}'.")
            if ident not in _ALLOWED_FUNCTIONS and ident not in _CONSTANTS:
                if ident not in seen_deps:
                    seen_deps.add(ident)
                    deps.append(ident)

    return tree, deps


def validate_and_extract_dependencies(formula: str) -> list[str]:
    """Validate formula AST and return deduplicated telemetry channel dependencies."""
    _, deps = _validate_ast(formula)
    return deps


def _as_array(val: np.ndarray | float, n: int) -> np.ndarray:
    if isinstance(val, np.ndarray):
        if val.shape == (n,):
            return val.astype(np.float64, copy=False)
        return np.broadcast_to(val.astype(np.float64, copy=False), (n,)).copy()
    return np.full(n, float(val), dtype=np.float64)


def _scalar_from_arg(val: np.ndarray | float, name: str) -> float:
    if isinstance(val, np.ndarray):
        if val.size == 0:
            raise MathFormulaError(f"'{name}' expects a numeric argument.")
        return float(val.flat[0])
    return float(val)


def _smooth_array(arr: np.ndarray, window_sec: float, dt_sec: float) -> np.ndarray:
    w_sec = max(0.02, min(2.0, float(window_sec)))
    dt = max(1e-4, float(dt_sec))
    win = max(1, int(round(w_sec / dt)))
    if win <= 1 or arr.size <= 2:
        return arr
    if win % 2 == 0:
        win += 1
    win = min(win, max(1, arr.size if arr.size % 2 == 1 else arr.size - 1))
    if win <= 1:
        return arr
    pad = win // 2
    padded = np.pad(arr, (pad, pad), mode="edge")
    kernel = np.ones(win, dtype=np.float64) / float(win)
    return np.convolve(padded, kernel, mode="valid")


def _eval_node(
    node: ast.AST,
    arrays: dict[str, np.ndarray],
    n: int,
    dt_sec: float,
) -> np.ndarray | float:
    if isinstance(node, ast.Expression):
        return _eval_node(node.body, arrays, n, dt_sec)

    if isinstance(node, ast.Constant):
        return float(node.value)

    if isinstance(node, ast.Name):
        if node.id in _CONSTANTS:
            return _CONSTANTS[node.id]
        if node.id in arrays:
            return arrays[node.id]
        raise MathFormulaError(f"Channel '{node.id}' was not provided for evaluation.")

    if isinstance(node, ast.UnaryOp):
        operand = _eval_node(node.operand, arrays, n, dt_sec)
        if isinstance(node.op, ast.UAdd):
            return operand
        if isinstance(node.op, ast.USub):
            return -operand
        raise MathFormulaError("Unsupported unary operator.")

    if isinstance(node, ast.BinOp):
        left = _eval_node(node.left, arrays, n, dt_sec)
        right = _eval_node(node.right, arrays, n, dt_sec)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            r_arr = _as_array(right, n)
            l_arr = _as_array(left, n)
            return np.where(np.abs(r_arr) > 1e-12, l_arr / np.where(np.abs(r_arr) > 1e-12, r_arr, 1.0), 0.0)
        if isinstance(node.op, ast.Mod):
            r_arr = _as_array(right, n)
            l_arr = _as_array(left, n)
            return np.where(np.abs(r_arr) > 1e-12, np.mod(l_arr, np.where(np.abs(r_arr) > 1e-12, r_arr, 1.0)), 0.0)
        if isinstance(node.op, ast.Pow):
            r_arr = np.clip(_as_array(right, n), -6.0, 6.0)
            l_arr = _as_array(left, n)
            with np.errstate(invalid="ignore", divide="ignore", over="ignore"):
                res = np.power(l_arr, r_arr)
            return np.nan_to_num(res, nan=0.0, posinf=0.0, neginf=0.0)
        raise MathFormulaError("Unsupported binary operator.")

    if isinstance(node, ast.Compare):
        left = _as_array(_eval_node(node.left, arrays, n, dt_sec), n)
        result = np.ones(n, dtype=bool)
        cur_left = left
        for op, comp_node in zip(node.ops, node.comparators):
            cur_right = _as_array(_eval_node(comp_node, arrays, n, dt_sec), n)
            if isinstance(op, ast.Lt):
                step = cur_left < cur_right
            elif isinstance(op, ast.LtE):
                step = cur_left <= cur_right
            elif isinstance(op, ast.Gt):
                step = cur_left > cur_right
            elif isinstance(op, ast.GtE):
                step = cur_left >= cur_right
            elif isinstance(op, ast.Eq):
                step = cur_left == cur_right
            elif isinstance(op, ast.NotEq):
                step = cur_left != cur_right
            else:
                raise MathFormulaError("Unsupported comparison operator.")
            result = result & step
            cur_left = cur_right
        return result.astype(np.float64)

    if isinstance(node, ast.BoolOp):
        vals = [_as_array(_eval_node(v, arrays, n, dt_sec), n) > 0.5 for v in node.values]
        if isinstance(node.op, ast.And):
            acc = vals[0]
            for v in vals[1:]:
                acc = acc & v
            return acc.astype(np.float64)
        if isinstance(node.op, ast.Or):
            acc = vals[0]
            for v in vals[1:]:
                acc = acc | v
            return acc.astype(np.float64)
        raise MathFormulaError("Unsupported boolean operator.")

    if isinstance(node, ast.Call):
        assert isinstance(node.func, ast.Name)
        fn = node.func.id
        args = [_eval_node(a, arrays, n, dt_sec) for a in node.args]

        if fn == "abs":
            if len(args) != 1:
                raise MathFormulaError("abs(x) takes 1 argument.")
            return np.abs(_as_array(args[0], n))
        if fn == "sqrt":
            if len(args) != 1:
                raise MathFormulaError("sqrt(x) takes 1 argument.")
            return np.sqrt(np.maximum(_as_array(args[0], n), 0.0))
        if fn == "min":
            if len(args) < 2:
                raise MathFormulaError("min(a, b, ...) takes at least 2 arguments.")
            arrs = [_as_array(a, n) for a in args]
            out = arrs[0]
            for a in arrs[1:]:
                out = np.minimum(out, a)
            return out
        if fn == "max":
            if len(args) < 2:
                raise MathFormulaError("max(a, b, ...) takes at least 2 arguments.")
            arrs = [_as_array(a, n) for a in args]
            out = arrs[0]
            for a in arrs[1:]:
                out = np.maximum(out, a)
            return out
        if fn == "avg":
            if len(args) < 2:
                raise MathFormulaError("avg(a, b, ...) takes at least 2 arguments.")
            arrs = [_as_array(a, n) for a in args]
            return np.mean(np.vstack(arrs), axis=0)
        if fn in ("clamp", "clip"):
            if len(args) != 3:
                raise MathFormulaError(f"{fn}(x, low, high) takes 3 arguments.")
            return np.clip(_as_array(args[0], n), _as_array(args[1], n), _as_array(args[2], n))
        if fn == "sin":
            if len(args) != 1:
                raise MathFormulaError("sin(x) takes 1 argument.")
            return np.sin(_as_array(args[0], n))
        if fn == "cos":
            if len(args) != 1:
                raise MathFormulaError("cos(x) takes 1 argument.")
            return np.cos(_as_array(args[0], n))
        if fn == "atan2":
            if len(args) != 2:
                raise MathFormulaError("atan2(y, x) takes 2 arguments.")
            return np.arctan2(_as_array(args[0], n), _as_array(args[1], n))
        if fn == "deg":
            if len(args) != 1:
                raise MathFormulaError("deg(x) takes 1 argument.")
            return np.degrees(_as_array(args[0], n))
        if fn == "rad":
            if len(args) != 1:
                raise MathFormulaError("rad(x) takes 1 argument.")
            return np.radians(_as_array(args[0], n))
        if fn in ("if", "where"):
            if len(args) != 3:
                raise MathFormulaError("if(condition, a, b) takes 3 arguments.")
            cond = _as_array(args[0], n) > 0.5
            return np.where(cond, _as_array(args[1], n), _as_array(args[2], n))
        if fn == "smooth":
            if len(args) not in (1, 2):
                raise MathFormulaError("smooth(x[, window_sec]) takes 1 or 2 arguments.")
            win_sec = _scalar_from_arg(args[1], "window_sec") if len(args) == 2 else 0.15
            return _smooth_array(_as_array(args[0], n), win_sec, dt_sec)
        if fn in ("rate", "deriv"):
            if len(args) != 1:
                raise MathFormulaError(f"{fn}(x) takes 1 argument.")
            arr = _as_array(args[0], n)
            if arr.size < 2:
                return np.zeros(n, dtype=np.float64)
            return np.gradient(arr, max(1e-4, float(dt_sec)))
        if fn == "delta":
            if len(args) != 1:
                raise MathFormulaError("delta(x) takes 1 argument.")
            arr = _as_array(args[0], n)
            return arr - arr[0] if arr.size > 0 else arr
        if fn == "pct":
            if len(args) != 1:
                raise MathFormulaError("pct(x) takes 1 argument.")
            return _as_array(args[0], n) * 100.0

    raise MathFormulaError("Unable to evaluate formula.")


def evaluate_math_formula(
    formula: str,
    channel_arrays: dict[str, np.ndarray],
    dt_sec: float = 1.0 / 60.0,
) -> np.ndarray:
    """Safely evaluate a validated math formula over aligned 1-D NumPy channel arrays."""
    tree, deps = _validate_ast(formula)
    missing = [d for d in deps if d not in channel_arrays]
    if missing:
        raise MathFormulaError(f"Missing required channel(s): {', '.join(missing)}.")

    n = 0
    clean_arrays: dict[str, np.ndarray] = {}
    for d in deps:
        arr = np.asarray(channel_arrays[d], dtype=np.float64)
        if arr.ndim != 1:
            raise MathFormulaError(f"Channel '{d}' is not a 1-D telemetry trace.")
        if n == 0:
            n = int(arr.size)
        elif int(arr.size) != n:
            raise MathFormulaError(f"Channel '{d}' length ({arr.size}) does not match {n}.")
        clean_arrays[d] = np.nan_to_num(arr, nan=0.0, posinf=0.0, neginf=0.0)

    if n == 0:
        if channel_arrays:
            first = next(iter(channel_arrays.values()))
            n = int(np.asarray(first).size)
        else:
            n = 1

    raw_out = _eval_node(tree, clean_arrays, n, dt_sec)
    out = _as_array(raw_out, n)
    return np.nan_to_num(out, nan=0.0, posinf=0.0, neginf=0.0)


def get_math_function_help() -> list[dict[str, str]]:
    """Return plain-English documentation for helper functions available in the Custom Math Builder."""
    return [
        {"name": "avg(a, b, ...)", "syntax": "avg(LFrideHeight, RFrideHeight)", "desc": "Average of two or more channels"},
        {"name": "smooth(x, sec)", "syntax": "smooth(LatAccel, 0.12)", "desc": "Smooth bumpy signals over a time window (seconds)"},
        {"name": "rate(x)", "syntax": "rate(LFshockDefl) * 1000", "desc": "Rate of change per second (e.g., shock velocity)"},
        {"name": "if(cond, a, b)", "syntax": "if(Speed > 40, LFrideHeight, 0)", "desc": "Conditional value when a rule is true vs false"},
        {"name": "sqrt(x)", "syntax": "sqrt(LatAccel**2 + LongAccel**2)", "desc": "Square root (clamped safely at 0)"},
        {"name": "abs(x)", "syntax": "abs(SteeringWheelAngle)", "desc": "Absolute value (always positive)"},
        {"name": "min(a, b) / max(a, b)", "syntax": "min(LFrideHeight, RFrideHeight)", "desc": "Smallest or largest value at each instant"},
        {"name": "clamp(x, lo, hi)", "syntax": "clamp(Throttle, 0, 1)", "desc": "Keep a value within lower and upper bounds"},
        {"name": "deg(x) / rad(x)", "syntax": "deg(SteeringWheelAngle)", "desc": "Convert radians ↔ degrees"},
        {"name": "delta(x)", "syntax": "delta(FuelLevel)", "desc": "Change since the start of the lap"},
        {"name": "pct(x)", "syntax": "pct(Throttle)", "desc": "Multiply 0–1 channel into 0–100%"},
        {"name": "pi / g", "syntax": "LatAccel / g", "desc": "Constants: pi (3.14159) and g (9.80665 m/s²)"},
    ]
