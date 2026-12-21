# Notes for working on this project

## Backlog / ideas (not yet implemented)

- **Log rotation**: `logs/latest.log` grows unbounded via `tee -a` in
  `docker-compose.yml`'s command (unlike the Docker JSON log driver, which
  already rotates via `max-size`/`max-file`). Fix with `logrotate` on
  `strato`, or replace `tee` with Python's `logging` + `RotatingFileHandler`.
- **Crash handling**: if the container is killed mid-encode (OOM,
  `docker kill`), a stray `tmp*` directory can be left behind in
  `timelapse/` (normally cleaned up by `TemporaryDirectory`, but not on
  SIGKILL). Clean up orphaned tmp dirs on `latest.py` startup. Also:
  no alerting if NASA stops serving new images (dead source, changed
  `Last-Modified` behavior, URL change) - a "no new image in N hours"
  warning (log line, or a push/email notification) would surface this.
- **Archiving**: `soho_c3_images/` grows forever (~288 images/day). Once
  a frame's data is baked into a finished timelapse video, the raw image
  arguably doesn't need to stay around forever - consider an age-based
  pruning or tarball-archival policy.
- **Gallery page**: a small static HTML page (servable next to the
  container on `strato`) embedding the current timelapse video(s), so
  viewing them doesn't require `make fetch-timelapse` + opening locally.
- **Multi-source support**: generalize `latest.py` to archive more than
  one fixed source URL (e.g. NASA SDO's `latest_<res>_<wavelength>.jpg`,
  which updates every 15 min on a predictable URL pattern) - currently
  everything is hardcoded to the LASCO C3 URL.
