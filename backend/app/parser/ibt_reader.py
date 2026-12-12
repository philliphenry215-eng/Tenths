"""Lightweight binary and YAML reader for iRacing .ibt telemetry files."""

from __future__ import annotations

import hashlib
import mmap
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import numpy as np
import yaml

# iRacing SDK variable type IDs -> NumPy dtype codes
_IRSDK_TYPE_TO_DTYPE: dict[int, str] = {
    0: "S1",   # irsdk_char
    1: "u1",   # irsdk_bool
    2: "i4",   # irsdk_int
    3: "u4",   # irsdk_bitField
    4: "f4",   # irsdk_float
    5: "f8",   # irsdk_double
}

_HEADER_SIZE = 112
_DISK_SUBHEADER_SIZE = 32
_VAR_HEADER_SIZE = 144

# Default V1 telemetry channels documented in docs/02-ibt-telemetry-and-setup-map.md
DEFAULT_V1_CHANNELS: tuple[str, ...] = (
    "SessionTime",
    "Lap",
    "LapCompleted",
    "LapDist",
    "LapDistPct",
    "LapCurrentLapTime",
    "LapLastLapTime",
    "OnPitRoad",
    "PlayerTrackSurface",
    "Speed",
    "RPM",
    "Gear",
    "Throttle",
    "Brake",
    "BrakeABSactive",
    "SteeringWheelAngle",
    "YawRate",
    "LatAccel",
    "LongAccel",
    "LFrideHeight",
    "RFrideHeight",
    "LRrideHeight",
    "RRrideHeight",
    "CFSRrideHeight",
    "LFshockDefl",
    "RFshockDefl",
    "LRshockDefl",
    "RRshockDefl",
    "LFshockVel",
    "RFshockVel",
    "LRshockVel",
    "RRshockVel",
    "dcBrakeBias",
    "dcABS",
    "dcTractionControl",
    "TrackTempCrew",
    "AirTemp",
    "AirDensity",
    "AirPressure",
    "RelativeHumidity",
    "WindVel",
    "WindDir",
    "YawNorth",
    "FuelLevel",
)


@dataclass(frozen=True)
class VarInfo:
    """Metadata describing a single telemetry channel inside an .ibt file."""

    name: str
    var_type: int
    offset: int
    count: int
    count_as_time: bool
    desc: str
    unit: str


@dataclass
class ParsedIBT:
    """Structured contents extracted from an iRacing .ibt file."""

    file_path: Path
    file_sha256: str
    ver: int
    tick_rate: int
    session_start_date: int
    session_start_time: float
    session_end_time: float
    session_lap_count: int
    record_count: int
    session_info_raw: str
    session_info: dict[str, Any]
    weekend_info: dict[str, Any]
    driver_info: dict[str, Any]
    player_car_info: dict[str, Any]
    car_setup: dict[str, Any]
    variables: dict[str, VarInfo]
    channels: dict[str, np.ndarray]


def compute_file_sha256(path: str | Path) -> str:
    """Compute SHA-256 hex digest of a file in streaming 1 MB chunks."""
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _decode_c_str(raw: bytes) -> str:
    return raw.split(b"\x00", 1)[0].decode("cp1252", errors="replace").strip()


def _decode_yaml_text(raw: bytes) -> str:
    cleaned = raw.split(b"\x00", 1)[0]
    try:
        return cleaned.decode("cp1252")
    except UnicodeDecodeError:
        return cleaned.decode("latin-1", errors="replace")


def _safe_load_irsdk_yaml(yaml_text: str) -> dict[str, Any]:
    """Parse iRacing SessionInfo YAML safely, handling minor formatting quirks."""
    try:
        loaded = yaml.safe_load(yaml_text)
        return loaded if isinstance(loaded, dict) else {}
    except yaml.YAMLError:
        # iRacing occasionally writes unescaped tabs or trailing control bytes in names
        sanitized = yaml_text.replace("\t", "  ")
        loaded = yaml.safe_load(sanitized)
        return loaded if isinstance(loaded, dict) else {}


def _extract_player_car(driver_info: dict[str, Any]) -> dict[str, Any]:
    driver_idx = driver_info.get("DriverCarIdx")
    drivers = driver_info.get("Drivers") or []
    for entry in drivers:
        if isinstance(entry, dict) and entry.get("CarIdx") == driver_idx:
            return entry
    for entry in drivers:
        if isinstance(entry, dict) and entry.get("CarIsPaceCar", 0) == 0:
            return entry
    return {}


def read_ibt(
    path: str | Path,
    channels: Iterable[str] | None = DEFAULT_V1_CHANNELS,
    compute_hash: bool = True,
) -> ParsedIBT:
    """Read header, SessionInfo YAML, and requested 60Hz channels from an .ibt file.

    Uses an OS memory map that is closed cleanly before returning so Windows file
    handles are never held open. Set compute_hash=False for fast on-demand reads.
    """
    ibt_path = Path(path)
    if not ibt_path.is_file():
        raise FileNotFoundError(f".ibt file not found: {ibt_path}")

    file_size = ibt_path.stat().st_size
    if file_size < _HEADER_SIZE + _DISK_SUBHEADER_SIZE:
        raise ValueError(f"File is too small to be a valid .ibt recording: {ibt_path}")

    file_sha256 = compute_file_sha256(ibt_path) if compute_hash else ""

    with open(ibt_path, "rb") as fh:
        header_bytes = fh.read(_HEADER_SIZE)
        ver, status, tick_rate, _si_upd, si_len, si_off, num_vars, var_hdr_off, _num_buf, buf_len = (
            struct.unpack_from("<10i", header_bytes, 0)
        )
        # First varBuf entry lives at offset 48 (tickCount @48, bufOffset @52)
        buf_offset = struct.unpack_from("<i", header_bytes, 52)[0]

        sub_bytes = fh.read(_DISK_SUBHEADER_SIZE)
        start_date, start_time, end_time, lap_count, record_count = struct.unpack_from(
            "<qddii", sub_bytes, 0
        )

        if num_vars <= 0 or buf_len <= 0:
            raise ValueError(f"Invalid .ibt header values (num_vars={num_vars}, buf_len={buf_len})")

        # Read variable header definitions
        fh.seek(var_hdr_off)
        var_table_bytes = fh.read(num_vars * _VAR_HEADER_SIZE)
        variables: dict[str, VarInfo] = {}
        for idx in range(num_vars):
            v_type, v_off, v_count, v_cat, raw_name, raw_desc, raw_unit = struct.unpack_from(
                "<iii?3x32s64s32s", var_table_bytes, idx * _VAR_HEADER_SIZE
            )
            name = _decode_c_str(raw_name)
            if not name:
                continue
            variables[name] = VarInfo(
                name=name,
                var_type=v_type,
                offset=v_off,
                count=v_count,
                count_as_time=bool(v_cat),
                desc=_decode_c_str(raw_desc),
                unit=_decode_c_str(raw_unit),
            )

        # Read and parse SessionInfo YAML
        fh.seek(si_off)
        yaml_raw_bytes = fh.read(si_len)
        session_info_raw = _decode_yaml_text(yaml_raw_bytes)
        session_info = _safe_load_irsdk_yaml(session_info_raw)

        weekend_info = session_info.get("WeekendInfo") or {}
        driver_info = session_info.get("DriverInfo") or {}
        car_setup = session_info.get("CarSetup") or {}
        player_car = _extract_player_car(driver_info)

        # Determine safe record count in sample buffer
        max_rows_in_file = max(0, (file_size - buf_offset) // buf_len)
        actual_records = min(record_count, max_rows_in_file) if record_count > 0 else max_rows_in_file

        wanted = list(variables.keys()) if channels is None else [c for c in channels if c in variables]
        extracted: dict[str, np.ndarray] = {}

        if actual_records > 0 and wanted:
            names: list[str] = []
            formats: list[str] = []
            offsets: list[int] = []
            for ch_name in wanted:
                vinfo = variables[ch_name]
                base_dtype = _IRSDK_TYPE_TO_DTYPE.get(vinfo.var_type)
                if base_dtype is None:
                    continue
                fmt = base_dtype if vinfo.count <= 1 else f"({vinfo.count},){base_dtype}"
                names.append(ch_name)
                formats.append(fmt)
                offsets.append(vinfo.offset)

            if names:
                row_dtype = np.dtype({"names": names, "formats": formats, "offsets": offsets, "itemsize": buf_len})
                with mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as mm:
                    view = np.frombuffer(mm, dtype=row_dtype, count=actual_records, offset=buf_offset)
                    try:
                        for ch_name in names:
                            arr = view[ch_name]
                            # Convert numeric channels cleanly into owned NumPy arrays so mmap closes safely
                            if arr.dtype.kind in ("f", "i", "u"):
                                extracted[ch_name] = np.array(
                                    arr,
                                    dtype=np.float64 if arr.dtype.kind == "f" else arr.dtype,
                                    copy=True,
                                )
                            else:
                                extracted[ch_name] = np.array(arr, copy=True)
                            del arr
                    finally:
                        del view

    return ParsedIBT(
        file_path=ibt_path,
        file_sha256=file_sha256,
        ver=ver,
        tick_rate=tick_rate,
        session_start_date=start_date,
        session_start_time=start_time,
        session_end_time=end_time,
        session_lap_count=lap_count,
        record_count=actual_records,
        session_info_raw=session_info_raw,
        session_info=session_info,
        weekend_info=weekend_info,
        driver_info=driver_info,
        player_car_info=player_car,
        car_setup=car_setup,
        variables=variables,
        channels=extracted,
    )
