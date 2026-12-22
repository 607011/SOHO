#!/usr/bin/env python3
"""
Builds an H.265 (or H.266, see --codec) timelapse MP4 from the individual
SOHO-C3 frames (.jpg, and .webp for frames archived before the switch away
from that format).

Each frame's display duration in the video is proportional to the real-time
gap to the next frame (taken from the filename SOHO-C3-YYYYmmdd-HHMM.<ext>),
clamped by --min-duration/--max-duration.
"""

import argparse
import re
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from timelapse_utils import (  # noqa: E402
    CODECS,
    DEFAULT_CODEC,
    DEFAULT_CRF,
    DEFAULT_FPS,
    DEFAULT_MAX_DURATION,
    DEFAULT_MIN_DURATION,
    DEFAULT_SCALE,
    check_encoder_available,
    clamp_duration,
    codec_video_args,
)

FILENAME_RE = re.compile(r"^SOHO-C3-(\d{8})-(\d{4})\.(jpg|webp)$")


def parse_frames(input_dir: Path) -> list[tuple[datetime, Path]]:
    # prefer .jpg over .webp when both exist for the same timestamp (can
    # happen right around the switch from one format to the other)
    by_ts: dict[datetime, Path] = {}
    for path in sorted(input_dir.glob("SOHO-C3-*.*")):
        m = FILENAME_RE.match(path.name)
        if not m:
            continue
        ts = datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M")
        if ts not in by_ts or (by_ts[ts].suffix == ".webp" and path.suffix == ".jpg"):
            by_ts[ts] = path
    return sorted(by_ts.items())


def escape_concat_path(path: Path) -> str:
    # ffmpeg concat format: path in single quotes, escape ' itself
    return str(path.resolve()).replace("'", "'\\''")


def compute_frame_durations(frames: list[tuple[datetime, Path]], scale: float,
                             min_duration: float, max_duration: float) -> list[float]:
    durations = []
    for i in range(len(frames) - 1):
        delta_seconds = (frames[i + 1][0] - frames[i][0]).total_seconds()
        durations.append(clamp_duration(delta_seconds, scale, min_duration, max_duration))
    # last frame: same duration as the previous transition (fallback: min_duration)
    durations.append(durations[-1] if durations else min_duration)
    return durations


def build_concat_file(frames: list[tuple[datetime, Path]], durations: list[float]) -> str:
    lines = []
    for (_, path), duration in zip(frames, durations):
        lines.append(f"file '{escape_concat_path(path)}'")
        lines.append(f"duration {duration:.6f}")
    # ffmpeg quirk: the last duration is ignored, so the last file must be repeated
    lines.append(f"file '{escape_concat_path(frames[-1][1])}'")

    return "\n".join(lines) + "\n"


def format_srt_timestamp(seconds: float) -> str:
    whole = int(seconds)
    millis = round((seconds - whole) * 1000)
    if millis >= 1000:  # rounding can carry into the next second
        whole += 1
        millis -= 1000
    hours, rem = divmod(whole, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def build_subtitle_file(
    durations: list[float],
    planets_per_frame: list[list[tuple[str, float, float]]] | None,
    comets_per_frame: list[list[tuple[float, float]]] | None,
) -> tuple[str | None, int]:
    """Builds an SRT subtitle track, timed to match the video's own frame
    durations, with one entry per frame that has a planet or comet note.
    Returns (None, 0) if there's nothing to say.

    mov_text (the MP4 soft-subtitle codec most players understand) has no
    real concept of per-object pixel positioning - this is a textual note
    per frame, not a label pinned to each planet/comet's position."""
    entries = []
    t = 0.0
    for idx, duration in enumerate(durations):
        notes = []
        planets = planets_per_frame[idx] if planets_per_frame is not None else []
        comets = comets_per_frame[idx] if comets_per_frame is not None else []
        if planets:
            notes.append(", ".join(p[0].capitalize() for p in planets))
        if comets:
            notes.append(f"{len(comets)} comet candidate(s)")
        if notes:
            entries.append((t, t + duration, "; ".join(notes)))
        t += duration

    if not entries:
        return None, 0

    lines = []
    for i, (start, end, text) in enumerate(entries, start=1):
        lines.append(str(i))
        lines.append(f"{format_srt_timestamp(start)} --> {format_srt_timestamp(end)}")
        lines.append(text)
        lines.append("")
    return "\n".join(lines), len(entries)


def format_ass_timestamp(seconds: float) -> str:
    total_centis = round(seconds * 100)
    centis = total_centis % 100
    total_secs = total_centis // 100
    secs = total_secs % 60
    total_mins = total_secs // 60
    mins = total_mins % 60
    hours = total_mins // 60
    return f"{hours:d}:{mins:02d}:{secs:02d}.{centis:02d}"


def rgb_to_ass_color(rgb: tuple[int, int, int]) -> str:
    # ASS colour override tags are &HBBGGRR& (note the reversed byte order)
    r, g, b = rgb
    return f"&H{b:02X}{g:02X}{r:02X}&"


ASS_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,{font_size},&H00FFFFFF,&H000000FF,&H00000000,&H64000000,0,0,0,0,100,100,0,0,1,1.5,0,7,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def build_ass_subtitle_file(
    durations: list[float],
    width: int,
    height: int,
    planets_per_frame: list[list[tuple[str, float, float]]] | None,
    comets_per_frame: list[list[tuple[float, float]]] | None,
    planet_finder,
    comet_finder,
) -> tuple[str | None, int]:
    """Builds an .ass subtitle track with one \\pos(x,y)-tagged event per
    planet/comet label, timed to match the video's own frame durations.
    Returns (None, 0) if there's nothing to say.

    Unlike mov_text, .ass supports real pixel positioning and is rendered
    that way by mpv-based players (IINA) and VLC - but no MP4 muxer accepts
    the "ass" subtitle codec, so this only works muxed into an MKV output."""
    entries = []
    t = 0.0
    for idx, duration in enumerate(durations):
        start, end = t, t + duration
        planets = planets_per_frame[idx] if planets_per_frame is not None else []
        comets = comets_per_frame[idx] if comets_per_frame is not None else []
        for name, x, y in planets:
            px = x + planet_finder.LABEL_OFFSET_PX
            py = y - planet_finder.LABEL_OFFSET_PX
            color = rgb_to_ass_color(planet_finder.LABEL_COLOR)
            tags = f"{{\\pos({px:.1f},{py:.1f})\\an7\\c{color}}}"
            entries.append((start, end, tags + name.capitalize()))
        for x, y in comets:
            px = x + comet_finder.LABEL_OFFSET_PX
            py = y - comet_finder.LABEL_OFFSET_PX
            color = rgb_to_ass_color(comet_finder.LABEL_COLOR)
            tags = f"{{\\pos({px:.1f},{py:.1f})\\an7\\c{color}}}"
            entries.append((start, end, tags + comet_finder.LABEL_TEXT))
        t += duration

    if not entries:
        return None, 0

    font_size = max(planet_finder.LABEL_FONT_SIZE, comet_finder.LABEL_FONT_SIZE)
    lines = [ASS_HEADER.format(width=width, height=height, font_size=font_size)]
    for start, end, text in entries:
        lines.append(f"Dialogue: 0,{format_ass_timestamp(start)},{format_ass_timestamp(end)},Default,,0,0,0,,{text}")
    return "\n".join(lines), len(entries)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, default=Path("soho_c3_images"))
    parser.add_argument("--output", type=Path, default=Path("timelapse/soho_c3_timelapse.mp4"))
    parser.add_argument("--scale", type=float, default=DEFAULT_SCALE,
                         help="Seconds of video per second of real time (default: 30 real minutes = 1 video second)")
    parser.add_argument("--min-duration", type=float, default=DEFAULT_MIN_DURATION,
                         help="Minimum frame duration in seconds (default: 1/25)")
    parser.add_argument("--max-duration", type=float, default=DEFAULT_MAX_DURATION,
                         help="Maximum frame duration in seconds, caps large gaps (default: 3.0)")
    parser.add_argument("--fps", type=int, default=DEFAULT_FPS, help="Output frame rate (default: 30)")
    parser.add_argument("--crf", type=int, default=DEFAULT_CRF, help="x265/vvenc CRF value, lower = better quality (default: 23)")
    parser.add_argument("--codec", choices=sorted(CODECS), default=DEFAULT_CODEC, help=f"Video codec (default: {DEFAULT_CODEC})")
    parser.add_argument("--no-labels", action="store_true",
                         help="Don't mark visible planets with a label on each frame")
    parser.add_argument("--no-comets", action="store_true",
                         help="Don't flag comet candidates (bright, moving point sources) on each frame")
    parser.add_argument("--label-method", choices=["burnin", "png_overlay", "subtitle", "ass_subtitle"], default="burnin",
                         help="How to convey planet/comet labels: burnin draws them directly into each "
                              "frame (default); png_overlay leaves the video frames untouched and "
                              "instead writes a separate transparent PNG per frame (markers/text only) "
                              "next to the output file; subtitle leaves the frames untouched and muxes "
                              "a soft mov_text subtitle track into the output MP4 instead (textual "
                              "notes only, not positioned per planet/comet - player support for "
                              "mov_text varies); ass_subtitle also leaves the frames untouched and muxes "
                              "a soft, pixel-positioned .ass subtitle track (rendered correctly by "
                              "mpv-based players like IINA, and by VLC) - but no MP4 muxer accepts .ass, "
                              "so the output is written as .mkv instead")
    args = parser.parse_args()

    try:
        check_encoder_available(args.codec)
    except RuntimeError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

    if args.label_method == "ass_subtitle" and args.output.suffix.lower() != ".mkv":
        original_output = args.output
        args.output = args.output.with_suffix(".mkv")
        print(f"--label-method=ass_subtitle needs a container that can hold .ass subtitles; "
              f"writing {args.output} instead of {original_output}.")

    frames = parse_frames(args.input_dir)
    if len(frames) < 2:
        print(f"Too few matching frames found in {args.input_dir} ({len(frames)}).", file=sys.stderr)
        sys.exit(1)

    print(f"{len(frames)} frames from {frames[0][0]} to {frames[-1][0]}.")

    planets_per_frame = None
    if not args.no_labels:
        from planet_finder import find_visible_planets_batch

        with Image.open(frames[0][1]) as im:
            img_w, img_h = im.size
        planets_per_frame = find_visible_planets_batch([f[0] for f in frames], img_w, img_h)

    comets_per_frame = None
    if not args.no_comets:
        from comet_finder import find_comet_candidates_batch

        with Image.open(frames[0][1]) as im:
            img_w, img_h = im.size
        comets_per_frame = find_comet_candidates_batch(frames, img_w, img_h, planets_per_frame)
        if any(comets_per_frame):
            print("Comet candidates found - these are unconfirmed, heuristic guesses; see comet_finder.py's "
                  "module docstring for caveats.")

    durations = compute_frame_durations(frames, args.scale, args.min_duration, args.max_duration)

    annotate_tmp = None
    subtitle_path = None
    subtitle_codec = None
    if planets_per_frame is not None or comets_per_frame is not None:
        import comet_finder
        import planet_finder

        if args.label_method == "burnin":
            annotate_tmp = tempfile.TemporaryDirectory(prefix="annotate_")
            annotate_dir = Path(annotate_tmp.name)
            resolved_frames = []
            for idx, (ts, path) in enumerate(frames):
                planets = planets_per_frame[idx] if planets_per_frame is not None else []
                comets = comets_per_frame[idx] if comets_per_frame is not None else []
                current_path = path
                notes = []
                if planets:
                    notes.append(", ".join(p[0].capitalize() for p in planets))
                    current_path = planet_finder.annotate_frame(current_path, planets, annotate_dir)
                if comets:
                    notes.append(f"{len(comets)} comet candidate(s)")
                    current_path = comet_finder.annotate_frame(current_path, comets, annotate_dir)
                if notes:
                    print(f"  {path.name}: {'; '.join(notes)}")
                resolved_frames.append((ts, current_path))
            frames = resolved_frames
        elif args.label_method == "png_overlay":  # video frames stay untouched, labels go into a separate PNG sequence
            overlay_dir = args.output.with_name(args.output.stem + "_overlay")
            overlay_dir.mkdir(parents=True, exist_ok=True)
            with Image.open(frames[0][1]) as im:
                size = im.size
            planet_font = ImageFont.load_default(size=planet_finder.LABEL_FONT_SIZE)
            comet_font = ImageFont.load_default(size=comet_finder.LABEL_FONT_SIZE)
            overlay_count = 0
            for idx, (ts, path) in enumerate(frames):
                planets = planets_per_frame[idx] if planets_per_frame is not None else []
                comets = comets_per_frame[idx] if comets_per_frame is not None else []
                if not planets and not comets:
                    continue
                overlay = Image.new("RGBA", size, (0, 0, 0, 0))
                draw = ImageDraw.Draw(overlay)
                notes = []
                if planets:
                    notes.append(", ".join(p[0].capitalize() for p in planets))
                    planet_finder.draw_labels(draw, planets, planet_font)
                if comets:
                    notes.append(f"{len(comets)} comet candidate(s)")
                    comet_finder.draw_labels(draw, comets, comet_font)
                overlay.save(overlay_dir / f"{path.stem}.png")
                overlay_count += 1
                print(f"  {path.name}: {'; '.join(notes)}")
            print(f"{overlay_count} overlay PNG(s) written to {overlay_dir}")

        elif args.label_method == "subtitle":  # video frames stay untouched, labels go into a soft mov_text subtitle track
            subtitle_content, subtitle_count = build_subtitle_file(durations, planets_per_frame, comets_per_frame)
            if subtitle_count == 0:
                print("  No planet/comet notes to add as subtitles.")
            else:
                with tempfile.NamedTemporaryFile("w", suffix=".srt", delete=False) as f:
                    f.write(subtitle_content)
                    subtitle_path = f.name
                subtitle_codec = "mov_text"
                print(f"  {subtitle_count} subtitle entries queued for muxing.")

        else:  # ass_subtitle: video frames stay untouched, labels go into a soft, positioned .ass subtitle track
            with Image.open(frames[0][1]) as im:
                img_w, img_h = im.size
            subtitle_content, subtitle_count = build_ass_subtitle_file(
                durations, img_w, img_h, planets_per_frame, comets_per_frame, planet_finder, comet_finder,
            )
            if subtitle_count == 0:
                print("  No planet/comet notes to add as subtitles.")
            else:
                with tempfile.NamedTemporaryFile("w", suffix=".ass", delete=False) as f:
                    f.write(subtitle_content)
                    subtitle_path = f.name
                subtitle_codec = "copy"
                print(f"  {subtitle_count} positioned .ass subtitle entries queued for muxing.")

    concat_content = build_concat_file(frames, durations)

    args.output.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
        f.write(concat_content)
        concat_path = f.name

    try:
        cmd = ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_path]
        if subtitle_path is not None:
            cmd += ["-i", subtitle_path]
        cmd += [
            "-fps_mode", "cfr", "-r", str(args.fps),
            "-pix_fmt", "yuv420p",
            *codec_video_args(args.codec, args.crf),
        ]
        if subtitle_path is not None:
            cmd += ["-map", "0:v", "-map", "1:s", "-c:s", subtitle_codec, "-disposition:s:0", "default"]
        if args.output.suffix.lower() in (".mp4", ".m4v"):
            cmd += ["-movflags", "+faststart"]  # mov/mp4-only option, harmless elsewhere but kept explicit
        cmd += [str(args.output)]
        print("Starting ffmpeg:", " ".join(cmd))
        subprocess.run(cmd, check=True)
    finally:
        Path(concat_path).unlink(missing_ok=True)
        if subtitle_path is not None:
            Path(subtitle_path).unlink(missing_ok=True)
        if annotate_tmp is not None:
            annotate_tmp.cleanup()

    print(f"Done: {args.output}")


if __name__ == "__main__":
    main()
