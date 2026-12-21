# SOHO C3 Archiver

Monitors the latest image from the LASCO-C3 coronagraph camera on NASA/ESA's
[SOHO satellite](https://soho.nascom.nasa.gov/), permanently archives every
new image as JPEG (the format NASA already serves, stored as-is), and can
generate a timelapse video from the collected image series.

![Current SOHO C3 image](https://soho.nascom.nasa.gov/data/realtime/c3/1024/latest.jpg)

*Embedded directly from the NASA server – always shows the current raw
image, not this project's archive.*

## How it works

- [latest.py](latest.py) polls `latest.jpg` from SOHO every 5 minutes,
  detects via `ETag`/`Last-Modified` whether a new image is available, and
  saves the response body unchanged as `.jpg` under `soho_c3_images/`
  (no re-encoding, so no extra quality loss). The filename contains the
  UTC timestamp from the `Last-Modified` header
  (`SOHO-C3-YYYYmmdd-HHMM.jpg`).
- The script runs continuously (infinite loop) in a Docker container on the
  vServer `strato`; `restart: unless-stopped` makes it survive reboots.
- Every time a new frame is saved, `latest.py` also extends the current
  rotation period's timelapse video (e.g. `timelapse/soho_c3_timelapse_2026-01.mp4`)
  by one more still frame for the *previous* image, now that its display
  duration is known (proportional to the real-time gap to the new frame,
  clamped by min/max values; the scale is configurable, see below). It
  encodes that single frame as a short H.265 clip and appends it via
  stream-copy concatenation (no re-encoding of the existing video).
  Progress is persisted in `timelapse/state.json`, so a restart picks up
  exactly where it left off. A new video file starts each rotation period
  (configurable, default one per calendar month), so no single file grows
  forever — unless the rotation period is set to `inf`.
- [scripts/make_timelapse.py](scripts/make_timelapse.py) is the batch
  equivalent: it builds one H.265/MP4 timelapse from a whole directory of
  JPEG images in one go (e.g. for a custom date range or different
  parameters), using the same proportional-duration logic.
- [planet_finder.py](planet_finder.py) computes (via `astropy`'s built-in
  ephemeris, no network access) which planets fall within the LASCO C3
  field of view for a given frame's timestamp, based on elongation and
  position angle relative to the Sun. By default `scripts/make_timelapse.py`
  draws a name label near each one found (the computed position is only
  approximate, so no ring); pass `--no-labels` to skip this (and the
  ephemeris computation entirely).

## Requirements

- Locally: Python 3 with `requests`, `pillow`, `astropy`, `numpy`
  (see [Pipfile](Pipfile)), `ffmpeg` (with `libx265` support),
  `rsync`, SSH access to the host `strato` (see `~/.ssh/config`)
- On `strato`: Docker + Docker Compose; the user `olau` must be in the
  `docker` group (the container itself gets `ffmpeg` via the Dockerfile)

## Usage

### Configuration

The remote host name, and the live timelapse's video scale and rotation
period, are read from `.env` (not checked in): the Makefile includes it
automatically for local commands, and `docker-compose.yml` passes it into
the container (`env_file`) for `latest.py`. Copy the example and adjust if
needed:

```bash
cp .env.example .env
```

| Variable            | Meaning                                                              | Default |
|----------------------|-----------------------------------------------------------------------|---------|
| `SSH_HOST`           | remote host for `make deploy`/`check`/`fetch-*`                       | `strato` |
| `TIMELAPSE_SCALE`    | seconds of live-timelapse video per second of real time               | `0.0000231481` (12h = 1s) |
| `TIMELAPSE_ROTATION` | rotation period for the live timelapse video: `<N>d`, `<N>m`, `<N>y`, or `inf` for a single ever-growing file | `1m` |

All default to the values above if `.env` is missing or a variable is
unset. Redeploy (`make deploy`) after changing `TIMELAPSE_SCALE` or
`TIMELAPSE_ROTATION` so the running container picks them up.

### Deploying to the vServer

```bash
make check     # checks whether Docker/Compose are present on the remote host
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

### Fetching the live-generated timelapse

`latest.py` already builds the live timelapse videos on `strato` as it
runs, one per rotation period (see `TIMELAPSE_ROTATION`). To pull the
finished files down locally:

```bash
make fetch-timelapse
```

Syncs `timelapse/soho_c3_timelapse_*.mp4` from `strato` into the local
`timelapse/` directory.

### Generating a timelapse from scratch

```bash
make timelapse
```

First fetches all images from `strato` into `soho_c3_images/` via `rsync`
(target `fetch-images`), then builds
`timelapse/soho_c3_timelapse.mp4` in one pass — useful for a custom date
range or different parameters than the live-generated videos. These
`TIMELAPSE_*` Makefile variables are independent of the `.env` ones above
(which only configure the live, server-side video).

Parameters can be overridden without changing any code, e.g.:

```bash
make timelapse TIMELAPSE_MAX_DURATION=5.0 TIMELAPSE_CRF=20
```

| Variable                   | Meaning                                                  | Default      |
|----------------------------|-----------------------------------------------------------|--------------|
| `TIMELAPSE_SCALE`          | seconds of video per second of real time                  | `0.0000115741` (1 video second = 1 real time day) |
| `TIMELAPSE_MIN_DURATION`   | minimum frame duration in seconds                          | `0.04`       |
| `TIMELAPSE_MAX_DURATION`   | maximum frame duration in seconds (caps large gaps)        | `3.0`        |
| `TIMELAPSE_FPS`            | output frame rate                                          | `30`         |
| `TIMELAPSE_CRF`            | x265 quality (lower = better/larger)                       | `23`         |
| `TIMELAPSE_ARGS`           | extra flags passed through, e.g. `--no-labels`               | *(empty)*    |

To skip the planet-ring overlay (and the `astropy` ephemeris computation
entirely):

```bash
make timelapse TIMELAPSE_ARGS=--no-labels
```

## Project structure

```
latest.py                   # continuous script: downloads & archives images, extends the live timelapse
timelapse_utils.py          # constants/helpers shared by latest.py and scripts/make_timelapse.py
planet_finder.py            # identifies & marks planets visible in a frame (astropy ephemeris)
scripts/make_timelapse.py   # batch-builds a timelapse MP4 from a directory of images
Dockerfile                  # image for latest.py (includes ffmpeg)
docker-compose.yml          # container operation (volumes, restart, logging)
Makefile                    # deploy, check, fetch-images, fetch-timelapse, timelapse
soho_c3_images/             # archived JPEG images (local & remote)
logs/                       # script output as a file (remote)
timelapse/                  # live timelapse video(s) + state.json (remote, fetchable locally)
```
