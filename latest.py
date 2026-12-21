#!/usr/bin/env python3

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import requests

from timelapse_utils import (
    DEFAULT_CODEC,
    DEFAULT_CRF,
    DEFAULT_FPS,
    DEFAULT_ROTATION,
    DEFAULT_SCALE,
    check_encoder_available,
    clamp_duration,
    codec_video_args,
    parse_rotation_period,
    rotation_bucket_label,
)

URL = "https://soho.nascom.nasa.gov/data/realtime/c3/1024/latest.jpg"
OUTPUT_DIR = Path("./soho_c3_images")
TIMELAPSE_DIR = Path("./timelapse")
STATE_FILE = TIMELAPSE_DIR / "state.json"
CHECK_INTERVAL_SECONDS = 300  # check every 5 minutes

# Configurable via .env (see docker-compose.yml's env_file)
TIMELAPSE_SCALE = float(os.environ.get("TIMELAPSE_SCALE") or DEFAULT_SCALE)
TIMELAPSE_ROTATION = parse_rotation_period(os.environ.get("TIMELAPSE_ROTATION") or DEFAULT_ROTATION)
TIMELAPSE_CODEC = os.environ.get("TIMELAPSE_CODEC") or DEFAULT_CODEC


def get_utc_timestamp(response: requests.Response) -> datetime:
    """Reads the Last-Modified header as a UTC datetime, falling back to now."""
    last_modified = response.headers.get("Last-Modified")
    if last_modified:
        try:
            dt = parsedate_to_datetime(last_modified)
            return dt.astimezone(timezone.utc)
        except (ValueError, TypeError):
            pass
    return datetime.now(timezone.utc)


def load_pending_frame() -> dict | None:
    if not STATE_FILE.exists():
        return None
    try:
        return json.loads(STATE_FILE.read_text())
    except (json.JSONDecodeError, OSError):
        return None


def save_pending_frame(path: Path, ts: datetime) -> None:
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"path": str(path), "ts": ts.isoformat()}))
    tmp.replace(STATE_FILE)


def encode_single_frame_clip(image_path: Path, duration: float, output_path: Path) -> None:
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-loop", "1", "-framerate", str(DEFAULT_FPS), "-t", f"{duration:.6f}",
            "-i", str(image_path),
            "-pix_fmt", "yuv420p",
            *codec_video_args(TIMELAPSE_CODEC, DEFAULT_CRF),
            "-movflags", "+faststart",
            str(output_path),
        ],
        check=True, capture_output=True,
    )


def append_frame_to_video(image_path: Path, ts: datetime, duration: float) -> None:
    """Appends one still frame, held for `duration` seconds, to the growing
    timelapse video for `ts`'s rotation period (a new video starts each
    period, as configured by TIMELAPSE_ROTATION; a single ever-growing file
    if it is "inf")."""
    label = rotation_bucket_label(ts, TIMELAPSE_ROTATION)
    video_path = TIMELAPSE_DIR / (f"soho_c3_timelapse_{label}.mp4" if label else "soho_c3_timelapse.mp4")

    with tempfile.TemporaryDirectory(dir=TIMELAPSE_DIR) as tmpdir:
        tmpdir = Path(tmpdir)
        clip_path = tmpdir / "clip.mp4"
        encode_single_frame_clip(image_path, duration, clip_path)

        if not video_path.exists():
            shutil.move(str(clip_path), str(video_path))
            return

        concat_list = tmpdir / "concat.txt"
        concat_list.write_text(f"file '{video_path.resolve()}'\nfile '{clip_path.resolve()}'\n")
        merged_path = tmpdir / "merged.mp4"
        subprocess.run(
            ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_list), "-c", "copy", str(merged_path)],
            check=True, capture_output=True,
        )
        shutil.move(str(merged_path), str(video_path))


def main():
    try:
        check_encoder_available(TIMELAPSE_CODEC)
    except (ValueError, RuntimeError, subprocess.CalledProcessError, FileNotFoundError) as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    TIMELAPSE_DIR.mkdir(parents=True, exist_ok=True)
    session = requests.Session()
    session.headers.update({"User-Agent": "SOHO-C3-Archiver/1.0"})

    etag = None
    last_modified = None
    pending = load_pending_frame()

    print(f"Starting monitoring of {URL} (interval: {CHECK_INTERVAL_SECONDS}s)...")

    while True:
        headers = {}
        if etag:
            headers["If-None-Match"] = etag
        if last_modified:
            headers["If-Modified-Since"] = last_modified

        try:
            response = session.get(URL, headers=headers, timeout=30)

            if response.status_code == 304:
                print(f"[{datetime.now(timezone.utc):%H:%M:%S} UTC] No change.")
            elif response.status_code == 200:
                etag = response.headers.get("ETag")
                last_modified = response.headers.get("Last-Modified")

                ts = get_utc_timestamp(response)
                filename = f"SOHO-C3-{ts:%Y%m%d-%H%M}.jpg"
                filepath = OUTPUT_DIR / filename

                if not filepath.exists():
                    filepath.write_bytes(response.content)
                    print(f"[{datetime.now(timezone.utc):%H:%M:%S} UTC] Saved: {filepath}")

                    if pending is not None:
                        pending_path = Path(pending["path"])
                        pending_ts = datetime.fromisoformat(pending["ts"])
                        if pending_path.exists():
                            duration = clamp_duration((ts - pending_ts).total_seconds(), scale=TIMELAPSE_SCALE)
                            try:
                                append_frame_to_video(pending_path, pending_ts, duration)
                                print(f"[{datetime.now(timezone.utc):%H:%M:%S} UTC] "
                                      f"Appended {pending_path.name} to timelapse (duration {duration:.3f}s)")
                            except (subprocess.CalledProcessError, OSError) as e:
                                print(f"[{datetime.now(timezone.utc):%H:%M:%S} UTC] Timelapse append failed: {e}")
                        else:
                            print(f"[{datetime.now(timezone.utc):%H:%M:%S} UTC] "
                                  f"Pending frame {pending_path} missing, skipping timelapse append.")

                    pending = {"path": str(filepath), "ts": ts.isoformat()}
                    save_pending_frame(filepath, ts)
                else:
                    print(f"[{datetime.now(timezone.utc):%H:%M:%S} UTC] File {filename} already exists.")
            else:
                print(f"[{datetime.now(timezone.utc):%H:%M:%S} UTC] Unexpected HTTP status: {response.status_code}")

        except requests.RequestException as e:
            print(f"[{datetime.now(timezone.utc):%H:%M:%S} UTC] Network error: {e}")

        time.sleep(CHECK_INTERVAL_SECONDS)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
