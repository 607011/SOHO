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
- [comet_finder.py](comet_finder.py) flags **comet candidates**: bright,
  roughly point-like blobs that are not a known planet and that both
  persist and visibly move across several consecutive frames, which rules
  out fixed stars and single-frame artifacts (cosmic-ray hits, saturation
  streaks). This is a rough heuristic, not astrometry - expect both false
  positives and missed real comets (see the module docstring for the
  details and a known blind spot around slow-moving sources). Candidates
  are labeled "Comet?" by `scripts/make_timelapse.py`; pass `--no-comets`
  to skip this.
- Both labels default to being drawn directly into each frame
  (`--label-method=burnin`). Two alternatives leave the video frames
  themselves untouched:
  - `--label-method=png_overlay` writes a separate transparent PNG per
    frame (just the markers/text, everything else alpha 0) into a
    `<output>_overlay/` directory next to the output video - useful for
    compositing the labels back in later, or keeping them as a toggleable
    layer (e.g. for the gallery page idea in [CLAUDE.md](CLAUDE.md))
    instead of baking them permanently into the footage.
  - `--label-method=subtitle` muxes a soft `mov_text` subtitle track into
    the output MP4 itself (one text note per annotated frame, timed to
    match that frame's display duration), flagged as the default subtitle
    track so capable players show it without the user having to dig
    through a menu. No extra files, but it's a textual note rather than a
    label positioned at each planet/comet's pixel coordinates, and player
    support for `mov_text` varies: QuickTime Player and VLC show it, but
    it's easy to miss in players, browser `<video>` tags, and mobile
    gallery apps that don't surface a subtitle track by default.
  - `--label-method=ass_subtitle` also leaves the frames untouched, but
    muxes a soft `.ass` subtitle track with real `\pos(x,y)` coordinates -
    a label actually pinned to each planet/comet, not just a text note.
    No MP4 muxer accepts `.ass`, so the output is written as `.mkv`
    instead. mpv-based players (IINA) render the positioned labels
    correctly; VLC lists the track but has a known issue rendering
    ffmpeg-muxed `.ass` tracks inside MKV (the track shows up but
    enabling it does nothing) - this is a VLC/ffmpeg interop quirk, not
    something fixable from this project's side.

## Requirements

- Locally: Python 3 with `requests`, `pillow`, `astropy`, `numpy`, `scipy`
  (see [Pipfile](Pipfile)), `ffmpeg` (with `libx265` support),
  `rsync`, SSH access to the host `strato` (see `~/.ssh/config`)
- On `strato`: Docker + Docker Compose; the user `olau` must be in the
  `docker` group (the container itself gets `ffmpeg` via the Dockerfile)

## Usage

### Configuration

Everything configurable is read from `.env` (not checked in): the Makefile
includes it automatically (as defaults — `?=` — so `make timelapse
VAR=...` can still override per invocation), and `docker-compose.yml`
passes it into the container (`env_file`) for `latest.py`. Copy the
example and adjust if needed:

```bash
cp .env.example .env
```

| Variable                 | Meaning                                                      | Default | Affects |
|---------------------------|-----------------------------------------------------------------|---------|---------|
| `SSH_HOST`                | remote host for `make deploy`/`check`/`fetch-*`                  | `strato` | Makefile |
| `TIMELAPSE_SCALE`         | seconds of video per second of real time                        | `0.0000231481` (12h = 1s) | live + batch |
| `TIMELAPSE_ROTATION`      | rotation period for the live timelapse video: `<N>d`, `<N>m`, `<N>y`, or `inf` for a single ever-growing file | `1m` | live only |
| `TIMELAPSE_MIN_DURATION`  | minimum frame duration in seconds                                | `0.04`  | batch only |
| `TIMELAPSE_MAX_DURATION`  | maximum frame duration in seconds (caps large gaps)              | `3.0`   | batch only |
| `TIMELAPSE_FPS`           | output frame rate                                                | `30`    | batch only |
| `TIMELAPSE_CRF`           | x265/vvenc quality (lower = better/larger)                       | `23`    | live + batch |
| `TIMELAPSE_CODEC`         | video codec: `hevc` (H.265) or `vvc` (H.266, needs a custom-built ffmpeg, see below) | `hevc` | live + batch |

"live" is the video `latest.py` continuously appends to on the server;
"batch" is `make timelapse` (below). All default to the values above if
`.env` is missing or a variable is unset. Redeploy (`make deploy`) after
changing a live-affecting variable so the running container picks it up.

`TIMELAPSE_CODEC=vvc` (H.266) is offered for the future rather than as a
practical choice today: almost no ffmpeg build includes `libvvenc` (it's
not in the Debian package the Dockerfile installs, nor in Homebrew's), and
essentially nothing can play VVC back yet (no browser, no QuickTime, no
hardware decoders). Both `latest.py` and `scripts/make_timelapse.py` check
on startup whether the configured codec's encoder is actually available
and exit with a clear error if not, rather than failing deep inside
ffmpeg.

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
range or different parameters than the live-generated videos. Reads the
same `TIMELAPSE_*` defaults from `.env` as the table above
(`TIMELAPSE_ROTATION` excepted, which doesn't apply here), and can be
overridden per invocation without changing any code or `.env`, e.g.:

```bash
make timelapse TIMELAPSE_MAX_DURATION=5.0 TIMELAPSE_CRF=20
```

There's also `TIMELAPSE_ARGS` for extra flags passed straight through to
`scripts/make_timelapse.py`, e.g. `--no-labels` to skip the planet-label
overlay (and the `astropy` ephemeris computation entirely), `--no-comets`
to skip the comet-candidate heuristic, or `--label-method=png_overlay` to
write labels as a separate transparent PNG sequence instead of burning
them into the frames:

```bash
make timelapse TIMELAPSE_ARGS="--no-labels --no-comets"
make timelapse TIMELAPSE_ARGS=--label-method=png_overlay
```

## Project structure

```
latest.py                   # continuous script: downloads & archives images, extends the live timelapse
timelapse_utils.py          # constants/helpers shared by latest.py and scripts/make_timelapse.py
planet_finder.py            # identifies & marks planets visible in a frame (astropy ephemeris)
comet_finder.py             # heuristically flags comet candidates (bright, moving point sources)
scripts/make_timelapse.py   # batch-builds a timelapse MP4 from a directory of images
Dockerfile                  # image for latest.py (includes ffmpeg)
docker-compose.yml          # container operation (volumes, restart, logging)
Makefile                    # deploy, check, fetch-images, fetch-timelapse, timelapse
soho_c3_images/             # archived JPEG images (local & remote)
logs/                       # script output as a file (remote)
timelapse/                  # live timelapse video(s) + state.json (remote, fetchable locally)
```
