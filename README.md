# SOHO C3 Archiver

Monitors the latest image from the LASCO-C3 coronagraph camera on NASA/ESA's
[SOHO satellite](https://soho.nascom.nasa.gov/), permanently archives every
new image as WebP, and can generate a timelapse video from the collected
image series.

![Current SOHO C3 image](https://soho.nascom.nasa.gov/data/realtime/c3/1024/latest.jpg)

*Embedded directly from the NASA server – always shows the current raw
image, not this project's archive.*

## How it works

- [latest.py](latest.py) polls `latest.jpg` from SOHO every 5 minutes,
  detects via `ETag`/`Last-Modified` whether a new image is available, and
  saves it as lossy `.webp` under `soho_c3_images/`. The filename contains
  the UTC timestamp from the `Last-Modified` header
  (`SOHO-C3-YYYYmmdd-HHMM.webp`).
- The script runs continuously (infinite loop) in a Docker container on the
  vServer `strato`; `restart: unless-stopped` makes it survive reboots.
- [scripts/make_timelapse.py](scripts/make_timelapse.py) builds an H.265/MP4
  timelapse from the collected WebP images via `ffmpeg`. Each frame's
  display duration is proportional to the real-time gap to the next frame
  (clamped by min/max values so individual frames neither flash by
  invisibly fast nor large data gaps stall the video for too long).

## Requirements

- Locally: Python 3, `ffmpeg` (with `libx265` and WebP support), `rsync`,
  SSH access to the host `strato` (see `~/.ssh/config`)
- On `strato`: Docker + Docker Compose; the user `olau` must be in the
  `docker` group

## Usage

### Deploying to the vServer

```bash
make check     # checks whether Docker/Compose are present on strato
make deploy    # syncs the project to ~/prod/SOHO and (re)starts the container
```

`deploy` automatically runs `check` first. The local image and log
directories are left untouched by the sync.

### Following logs on the server

The container writes its output both to the Docker log and to
`~/prod/SOHO/logs/latest.log` (volume mount). Follow it live without
logging in:

```bash
ssh strato 'tail -f ~/prod/SOHO/logs/latest.log'
```

Alternatively via Docker directly on the server:

```bash
ssh strato 'cd ~/prod/SOHO && docker compose logs -f'
```

### Generating a timelapse

```bash
make timelapse
```

First fetches all images from `strato` into `soho_c3_images/` via `rsync`
(target `fetch-images`), then generates
`timelapse/soho_c3_timelapse.mp4`.

Parameters can be overridden without changing any code, e.g.:

```bash
make timelapse TIMELAPSE_MAX_DURATION=5.0 TIMELAPSE_CRF=20
```

| Variable                   | Meaning                                                  | Default      |
|----------------------------|-----------------------------------------------------------|--------------|
| `TIMELAPSE_SCALE`          | seconds of video per second of real time                  | `0.000555556` (30 real minutes = 1 video second) |
| `TIMELAPSE_MIN_DURATION`   | minimum frame duration in seconds                          | `0.04`       |
| `TIMELAPSE_MAX_DURATION`   | maximum frame duration in seconds (caps large gaps)        | `3.0`        |
| `TIMELAPSE_FPS`            | output frame rate                                          | `30`         |
| `TIMELAPSE_CRF`            | x265 quality (lower = better/larger)                       | `23`         |

## Project structure

```
latest.py                   # continuous script: downloads & archives images
scripts/make_timelapse.py   # generates the timelapse MP4
Dockerfile                  # image for latest.py
docker-compose.yml          # container operation (volumes, restart, logging)
Makefile                    # deploy, check, fetch-images, timelapse
soho_c3_images/             # archived WebP images (local & remote)
logs/                       # script output as a file (remote)
timelapse/                  # generated timelapse videos (local)
```
