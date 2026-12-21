"""Identifies which planets fall within a LASCO C3 frame's field of view,
and where on the frame they appear, for overlay annotation.

Uses astropy's built-in ephemeris (no network access needed). Positions are
computed geocentrically, which is an adequate approximation for SOHO's
location near Earth-Sun L1 at the elongations/planets relevant here.
"""

from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

LABEL_OFFSET_PX = 10
LABEL_COLOR = (255, 255, 0)
LABEL_FONT_SIZE = 20

# LASCO C3 plate scale (NASA SOHO/LASCO instrument specification)
PLATE_SCALE_ARCSEC_PER_PX = 56.0

PLANETS = ["mercury", "venus", "mars", "jupiter", "saturn", "uranus", "neptune"]


def find_visible_planets_batch(timestamps: list[datetime], width: int, height: int) -> list[list[tuple[str, float, float]]]:
    """For each timestamp, returns a list of (planet_name, x, y) pixel
    positions for planets that fall within a width x height frame centered
    on the Sun."""
    from astropy.coordinates import get_body, get_sun
    from astropy.time import Time

    t = Time(timestamps)
    sun = get_sun(t)
    cx, cy = width / 2, height / 2

    per_frame: list[list[tuple[str, float, float]]] = [[] for _ in timestamps]

    for name in PLANETS:
        body = get_body(name, t)
        elongation_deg = sun.separation(body).deg
        pa_deg = sun.position_angle(body).deg  # measured from north, through east

        elongation_px = elongation_deg * 3600 / PLATE_SCALE_ARCSEC_PER_PX
        theta = np.radians(pa_deg)
        # image convention: north up, west right (standard LASCO orientation)
        x = cx - elongation_px * np.sin(theta)
        y = cy - elongation_px * np.cos(theta)

        visible = (x >= 0) & (x < width) & (y >= 0) & (y < height)
        for i in np.atleast_1d(np.where(visible)[0]):
            per_frame[i].append((name, float(np.atleast_1d(x)[i]), float(np.atleast_1d(y)[i])))

    return per_frame


def draw_labels(draw: ImageDraw.ImageDraw, planets: list[tuple[str, float, float]], font: ImageFont.ImageFont) -> None:
    """Draws a name label near each given planet position onto an existing
    drawing context (no ring, since the computed position is only
    approximate). Shared by annotate_frame (burn-in) and the png_overlay
    label method in scripts/make_timelapse.py."""
    for name, x, y in planets:
        draw.text((x + LABEL_OFFSET_PX, y - LABEL_OFFSET_PX), name.capitalize(), fill=LABEL_COLOR, font=font)


def annotate_frame(image_path: Path, planets: list[tuple[str, float, float]], out_dir: Path) -> Path:
    """Draws a name label near each given planet position directly into the
    frame, saving the result into out_dir under the original filename."""
    img = Image.open(image_path).convert("RGB")
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=LABEL_FONT_SIZE)
    draw_labels(draw, planets, font)

    out_path = out_dir / image_path.name
    img.save(out_path, format="JPEG", quality=95)
    return out_path
