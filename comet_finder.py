"""Heuristic detector for comet *candidates* in a sequence of LASCO C3
frames.

This is loosely modeled on how citizen scientists spot new comets in SOHO
data (the Sungrazer Project): a comet shows up as a bright, roughly
point-like blob that is not a star (stars are fixed from frame to frame),
not a known planet (predictable via planet_finder.py), and not one of the
camera's own artifacts (the burned-in occulter/ring graphic, the
timestamp, cosmic-ray hits, or the long saturation streaks a bright
source can bloom into - see the long diagonal streak visible in many C3
frames). A candidate must both persist across several consecutive frames
and visibly move, which rules out fixed stars/graphics (persist, don't
move) and single-frame artifacts (move randomly, don't persist).

This is a rough brightness/shape/tracking heuristic, not astrometry: it
will both miss real comets and flag false positives (noise, an unmasked
artifact, a fast-moving asteroid). Treat its output as "worth a look", not
as confirmed detections.

Known blind spot: a source moving less than roughly STAR_MATCH_RADIUS_PX
between consecutive frames is indistinguishable from a jittery fixed star
and gets discarded along with it (verified empirically: this project's
own archive needed that large a radius before every background star
stopped producing false "moving" tracks from compression noise alone). At
the typical ~5-20 minute frame cadence, this only leaves room to catch
comets moving faster than roughly STAR_MATCH_RADIUS_PX per frame-to-frame
gap - real sungrazers near perihelion often do move that fast, but slower
ones will be missed.
"""

from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy import ndimage
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

BRIGHTNESS_THRESHOLD = 200  # 0-255 grayscale
MIN_BLOB_AREA_PX = 3
MAX_BLOB_AREA_PX = 150
MAX_BLOB_ASPECT_RATIO = 2.5  # bounding-box long/short side; rejects elongated streaks

OCCULTER_RADIUS_PX = 110  # masks the dark occulter disk + its white "O" ring graphic
TIMESTAMP_BOX_PX = (400, 60)  # (width, height) of the burned-in timestamp, from the bottom-left corner
PLANET_EXCLUSION_RADIUS_PX = 20  # ignore sources this close to a known planet's predicted position

# The background star field is dense, so moving sources must first be told
# apart from it: any detection that reappears at ~the same spot in even one
# other frame is a fixed star (or an unmasked bit of fixed graphics), not a
# comet, and is discarded before any frame-to-frame tracking happens.
# JPEG/WebP compression visibly jitters a blob's measured centroid by more
# than might be expected (tested empirically against this project's own
# archive); STAR_MATCH_RADIUS_PX is set with a safety margin above where
# that jitter alone would otherwise produce false "moving" tracks.
STAR_MATCH_RADIUS_PX = 12.0
STAR_MIN_FRAME_COUNT = 2

MAX_COMET_SPEED_PX_PER_HOUR = 40.0
MIN_MATCH_DISTANCE_PX = 10.0
MAX_MATCH_DISTANCE_PX = 200.0
MIN_TRACK_FRAMES = 3
MIN_TRACK_MOVEMENT_PX = 8.0

LABEL_TEXT = "Comet?"
LABEL_OFFSET_PX = 10
LABEL_COLOR = (255, 80, 80)
LABEL_FONT_SIZE = 20


def _frame_sources(image_path: Path, width: int, height: int,
                    exclude: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Finds bright, roughly point-like blobs in one frame, excluding the
    occulter/ring graphic, the timestamp corner, and any position in
    `exclude` (e.g. known planets)."""
    with Image.open(image_path) as img:
        arr = np.asarray(img.convert("L"), dtype=np.uint8)

    mask = arr >= BRIGHTNESS_THRESHOLD

    cy, cx = height / 2, width / 2
    yy, xx = np.ogrid[:height, :width]
    mask &= (xx - cx) ** 2 + (yy - cy) ** 2 >= OCCULTER_RADIUS_PX ** 2

    ts_w, ts_h = TIMESTAMP_BOX_PX
    mask[height - ts_h:, :ts_w] = False

    labeled, n = ndimage.label(mask)
    sources = []
    # find_objects() gives each blob's bounding-box slice in one pass, so the
    # per-blob work below stays confined to that small sub-array instead of
    # rescanning the whole frame once per blob (there can be 100+ per frame)
    for i, slc in enumerate(ndimage.find_objects(labeled, max_label=n), start=1):
        if slc is None:
            continue
        sub_mask = labeled[slc] == i
        area = int(sub_mask.sum())
        if not (MIN_BLOB_AREA_PX <= area <= MAX_BLOB_AREA_PX):
            continue
        bbox_h, bbox_w = sub_mask.shape
        if max(bbox_w, bbox_h) / min(bbox_w, bbox_h) > MAX_BLOB_ASPECT_RATIO:
            continue  # elongated: a saturation streak or cosmic-ray track, not a point source
        ys_local, xs_local = np.nonzero(sub_mask)
        x = float(xs_local.mean()) + slc[1].start
        y = float(ys_local.mean()) + slc[0].start
        if any((x - ex) ** 2 + (y - ey) ** 2 < PLANET_EXCLUSION_RADIUS_PX ** 2 for ex, ey in exclude):
            continue
        sources.append((x, y))
    return sources


def _remove_fixed_sources(
    per_frame_sources: list[list[tuple[float, float]]],
) -> list[list[tuple[float, float]]]:
    """Clusters detections across *all* frames by position and discards any
    cluster seen in STAR_MIN_FRAME_COUNT+ distinct frames: a real comet
    moves, so only a fixed star or an unmasked bit of static graphics stays
    in the same spot that often."""
    all_points = [(i, x, y) for i, sources in enumerate(per_frame_sources) for x, y in sources]
    if not all_points:
        return per_frame_sources

    coords = np.array([(x, y) for _, x, y in all_points])
    n = len(all_points)
    pairs = cKDTree(coords).query_pairs(r=STAR_MATCH_RADIUS_PX, output_type="ndarray")
    if len(pairs):
        adjacency = coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])), shape=(n, n))
        _, labels = connected_components(adjacency, directed=False)
    else:
        labels = np.arange(n)

    frames_per_label: dict[int, set[int]] = {}
    for (frame_idx, _, _), label in zip(all_points, labels):
        frames_per_label.setdefault(int(label), set()).add(frame_idx)
    fixed_labels = {label for label, frame_idxs in frames_per_label.items() if len(frame_idxs) >= STAR_MIN_FRAME_COUNT}

    filtered: list[list[tuple[float, float]]] = [[] for _ in per_frame_sources]
    for (frame_idx, x, y), label in zip(all_points, labels):
        if int(label) not in fixed_labels:
            filtered[frame_idx].append((x, y))
    return filtered


def find_comet_candidates_batch(
    frames: list[tuple[datetime, Path]],
    width: int,
    height: int,
    planets_per_frame: list[list[tuple[str, float, float]]] | None = None,
) -> list[list[tuple[float, float]]]:
    """For each frame, returns the (x, y) positions of comet candidates:
    bright point sources that persist and visibly move across at least
    MIN_TRACK_FRAMES consecutive frames, after excluding the occulter/ring
    graphic, the timestamp, and any known planet position."""
    if planets_per_frame is None:
        planets_per_frame = [[] for _ in frames]

    per_frame_sources = [
        _frame_sources(path, width, height, [(x, y) for _, x, y in planets])
        for (_, path), planets in zip(frames, planets_per_frame)
    ]
    per_frame_sources = _remove_fixed_sources(per_frame_sources)

    # greedy nearest-neighbour tracking: each open track is [(frame_idx, x, y), ...]
    open_tracks: list[list[tuple[int, float, float]]] = [[(0, x, y)] for x, y in per_frame_sources[0]]
    finished_tracks: list[list[tuple[int, float, float]]] = []

    for i in range(1, len(frames)):
        delta_hours = max((frames[i][0] - frames[i - 1][0]).total_seconds() / 3600, 1e-6)
        max_dist = min(MAX_MATCH_DISTANCE_PX, max(MIN_MATCH_DISTANCE_PX, MAX_COMET_SPEED_PX_PER_HOUR * delta_hours))

        unmatched = list(per_frame_sources[i])
        still_open = []
        for track in open_tracks:
            _, last_x, last_y = track[-1]
            best, best_dist = None, max_dist
            for x, y in unmatched:
                d = ((x - last_x) ** 2 + (y - last_y) ** 2) ** 0.5
                if d <= best_dist:
                    best, best_dist = (x, y), d
            if best is not None:
                track.append((i, *best))
                unmatched.remove(best)
                still_open.append(track)
            else:
                finished_tracks.append(track)
        still_open.extend([(i, x, y)] for x, y in unmatched)
        open_tracks = still_open

    finished_tracks.extend(open_tracks)

    per_frame_candidates: list[list[tuple[float, float]]] = [[] for _ in frames]
    for track in finished_tracks:
        if len(track) < MIN_TRACK_FRAMES:
            continue
        (_, x0, y0), (_, x1, y1) = track[0], track[-1]
        if ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5 < MIN_TRACK_MOVEMENT_PX:
            continue
        for frame_idx, x, y in track:
            per_frame_candidates[frame_idx].append((x, y))

    return per_frame_candidates


def draw_labels(draw: ImageDraw.ImageDraw, candidates: list[tuple[float, float]], font: ImageFont.ImageFont) -> None:
    """Draws a 'Comet?' label near each candidate position onto an existing
    drawing context. Shared by annotate_frame (burn-in) and the png_overlay
    label method in scripts/make_timelapse.py."""
    for x, y in candidates:
        draw.text((x + LABEL_OFFSET_PX, y - LABEL_OFFSET_PX), LABEL_TEXT, fill=LABEL_COLOR, font=font)


def annotate_frame(image_path: Path, candidates: list[tuple[float, float]], out_dir: Path) -> Path:
    """Draws a 'Comet?' label near each candidate position directly into the
    frame, saving the result into out_dir under the original filename."""
    img = Image.open(image_path).convert("RGB")
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=LABEL_FONT_SIZE)
    draw_labels(draw, candidates, font)

    out_path = out_dir / image_path.name
    img.save(out_path, format="JPEG", quality=95)
    return out_path
