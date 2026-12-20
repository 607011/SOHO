#!/usr/bin/env python3
"""
Baut aus den SOHO-C3-WebP-Einzelbildern eine Zeitraffer-MP4 (H.265).

Die Anzeigedauer jedes Frames im Video ist proportional zum realen
Zeitabstand zum nächsten Frame (aus dem Dateinamen SOHO-C3-YYYYmmdd-HHMM.webp),
begrenzt durch --min-duration/--max-duration.
"""

import argparse
import re
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

FILENAME_RE = re.compile(r"^SOHO-C3-(\d{8})-(\d{4})\.webp$")


def parse_frames(input_dir: Path) -> list[tuple[datetime, Path]]:
    frames = []
    for path in sorted(input_dir.glob("SOHO-C3-*.webp")):
        m = FILENAME_RE.match(path.name)
        if not m:
            continue
        ts = datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M")
        frames.append((ts, path))
    frames.sort(key=lambda f: f[0])
    return frames


def escape_concat_path(path: Path) -> str:
    # ffmpeg concat-Format: Pfad in einfachen Anführungszeichen, ' selbst escapen
    return str(path.resolve()).replace("'", "'\\''")


def build_concat_file(frames: list[tuple[datetime, Path]], scale: float,
                       min_duration: float, max_duration: float) -> str:
    lines = []
    durations = []
    for i in range(len(frames) - 1):
        delta_seconds = (frames[i + 1][0] - frames[i][0]).total_seconds()
        duration = max(min_duration, min(max_duration, delta_seconds * scale))
        durations.append(duration)
    # letzter Frame: gleiche Dauer wie der vorletzte Übergang (Fallback: min_duration)
    durations.append(durations[-1] if durations else min_duration)

    for (_, path), duration in zip(frames, durations):
        lines.append(f"file '{escape_concat_path(path)}'")
        lines.append(f"duration {duration:.6f}")
    # ffmpeg-Quirk: letzte duration wird ignoriert, letzte Datei muss wiederholt werden
    lines.append(f"file '{escape_concat_path(frames[-1][1])}'")

    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, default=Path("soho_c3_images"))
    parser.add_argument("--output", type=Path, default=Path("timelapse/soho_c3_timelapse.mp4"))
    parser.add_argument("--scale", type=float, default=1 / 1800,
                         help="Sekunden Video pro Sekunde Realzeit (Default: 30 Realminuten = 1 Videosekunde)")
    parser.add_argument("--min-duration", type=float, default=1 / 25,
                         help="Minimale Frame-Dauer in Sekunden (Default: 1/25)")
    parser.add_argument("--max-duration", type=float, default=3.0,
                         help="Maximale Frame-Dauer in Sekunden, begrenzt große Lücken (Default: 3.0)")
    parser.add_argument("--fps", type=int, default=30, help="Ausgabe-Framerate (Default: 30)")
    parser.add_argument("--crf", type=int, default=23, help="x265 CRF-Wert, niedriger = bessere Qualität (Default: 23)")
    args = parser.parse_args()

    frames = parse_frames(args.input_dir)
    if len(frames) < 2:
        print(f"Zu wenige passende Frames in {args.input_dir} gefunden ({len(frames)}).", file=sys.stderr)
        sys.exit(1)

    print(f"{len(frames)} Frames von {frames[0][0]} bis {frames[-1][0]}.")

    concat_content = build_concat_file(frames, args.scale, args.min_duration, args.max_duration)

    args.output.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
        f.write(concat_content)
        concat_path = f.name

    try:
        cmd = [
            "ffmpeg", "-y",
            "-f", "concat", "-safe", "0", "-i", concat_path,
            "-fps_mode", "cfr", "-r", str(args.fps),
            "-pix_fmt", "yuv420p",
            "-c:v", "libx265", "-crf", str(args.crf), "-tag:v", "hvc1",
            "-movflags", "+faststart",
            str(args.output),
        ]
        print("Starte ffmpeg:", " ".join(cmd))
        subprocess.run(cmd, check=True)
    finally:
        Path(concat_path).unlink(missing_ok=True)

    print(f"Fertig: {args.output}")


if __name__ == "__main__":
    main()
