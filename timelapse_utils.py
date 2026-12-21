"""Shared constants and helpers for timelapse generation, used both by the
continuous archiver (latest.py) and the batch builder (scripts/make_timelapse.py)."""

import re
from datetime import datetime

DEFAULT_SCALE = 1 / 43200  # seconds of video per second of real time (12 real hours = 1 video second)
DEFAULT_MIN_DURATION = 1 / 25  # seconds
DEFAULT_MAX_DURATION = 3.0  # seconds, caps large gaps
DEFAULT_FPS = 30
DEFAULT_CRF = 23
DEFAULT_ROTATION = "1m"

ROTATION_RE = re.compile(r"^(\d+)([dmy])$")


def clamp_duration(delta_seconds: float, scale: float = DEFAULT_SCALE,
                    min_duration: float = DEFAULT_MIN_DURATION,
                    max_duration: float = DEFAULT_MAX_DURATION) -> float:
    return max(min_duration, min(max_duration, delta_seconds * scale))


def parse_rotation_period(spec: str) -> tuple[str, int] | None:
    """Parses a video-rotation period spec: "<N>d" (days), "<N>m" (months),
    "<N>y" (years), or "inf" for a single file that never rotates. Returns
    (unit, N) or None for "inf"."""
    spec = spec.strip().lower()
    if spec in ("inf", "none"):
        return None
    m = ROTATION_RE.match(spec)
    if not m or int(m.group(1)) < 1:
        raise ValueError(f"Invalid rotation period {spec!r} (expected e.g. '90d', '2m', '1y', or 'inf')")
    return m.group(2), int(m.group(1))


def rotation_bucket_label(ts: datetime, rotation: tuple[str, int] | None) -> str | None:
    """Returns a filename-safe label identifying which rotation period `ts`
    falls into, or None if `rotation` is None (no rotation, single file)."""
    if rotation is None:
        return None
    unit, n = rotation

    if unit == "d":
        bucket = ts.toordinal() // n
        start = datetime.fromordinal(bucket * n)
        return f"{start:%Y-%m-%d}"
    if unit == "m":
        month_index = ts.year * 12 + (ts.month - 1)
        bucket = month_index // n
        start_year, start_month = divmod(bucket * n, 12)
        return f"{start_year:04d}-{start_month + 1:02d}"
    if unit == "y":
        bucket = ts.year // n
        return f"{bucket * n:04d}"

    raise AssertionError(f"unreachable: unit={unit!r}")
