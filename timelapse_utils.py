"""Shared constants and helpers for timelapse generation, used both by the
continuous archiver (latest.py) and the batch builder (scripts/make_timelapse.py)."""

DEFAULT_SCALE = 1 / 1800  # seconds of video per second of real time (30 real minutes = 1 video second)
DEFAULT_MIN_DURATION = 1 / 25  # seconds
DEFAULT_MAX_DURATION = 3.0  # seconds, caps large gaps
DEFAULT_FPS = 30
DEFAULT_CRF = 23


def clamp_duration(delta_seconds: float, scale: float = DEFAULT_SCALE,
                    min_duration: float = DEFAULT_MIN_DURATION,
                    max_duration: float = DEFAULT_MAX_DURATION) -> float:
    return max(min_duration, min(max_duration, delta_seconds * scale))
