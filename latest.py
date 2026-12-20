#!/usr/bin/env python3

import io
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import requests
from PIL import Image

URL = "https://soho.nascom.nasa.gov/data/realtime/c3/1024/latest.jpg"
OUTPUT_DIR = Path("./soho_c3_images")
CHECK_INTERVAL_SECONDS = 300  # check every 5 minutes
WEBP_QUALITY = 85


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


def main():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    session = requests.Session()
    session.headers.update({"User-Agent": "SOHO-C3-Archiver/1.0"})

    etag = None
    last_modified = None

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
                filename = f"SOHO-C3-{ts:%Y%m%d-%H%M}.webp"
                filepath = OUTPUT_DIR / filename

                if not filepath.exists():
                    img = Image.open(io.BytesIO(response.content))
                    img.save(filepath, format="WEBP", quality=WEBP_QUALITY)
                    print(f"[{datetime.now(timezone.utc):%H:%M:%S} UTC] Saved: {filepath}")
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
