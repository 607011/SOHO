# SOHO C3 Archiver

Überwacht das aktuelle Bild der LASCO-C3-Koronagraphenkamera des
[SOHO-Satelliten](https://soho.nascom.nasa.gov/) der NASA/ESA, archiviert
jedes neue Bild dauerhaft als WebP und kann aus der gesammelten Bildserie
eine Zeitraffer-Videoaufnahme erzeugen.

![Aktuelles SOHO-C3-Bild](https://soho.nascom.nasa.gov/data/realtime/c3/1024/latest.jpg)

*Direkt vom NASA-Server eingebunden – zeigt stets das aktuelle Rohbild, nicht
den Archivbestand dieses Projekts.*

## Funktionsweise

- [latest.py](latest.py) pollt alle 5 Minuten `latest.jpg` von SOHO, erkennt
  über `ETag`/`Last-Modified`, ob ein neues Bild vorliegt, und speichert es
  verlustbehaftet als `.webp` unter `soho_c3_images/`. Der Dateiname enthält
  den UTC-Zeitstempel aus dem `Last-Modified`-Header
  (`SOHO-C3-YYYYmmdd-HHMM.webp`).
- Das Skript läuft dauerhaft (Endlosschleife) in einem Docker-Container auf
  dem vServer `strato`, mit `restart: unless-stopped` übersteht er Reboots.
- [scripts/make_timelapse.py](scripts/make_timelapse.py) baut aus den
  gesammelten WebP-Bildern per `ffmpeg` eine H.265/MP4-Zeitraffer-Aufnahme.
  Die Anzeigedauer jedes Frames ist proportional zum realen Zeitabstand zum
  nächsten Frame (begrenzt durch Min-/Max-Werte, damit weder einzelne Frames
  unsichtbar kurz noch große Datenlücken unerträglich lang stehen bleiben).

## Voraussetzungen

- Lokal: Python 3, `ffmpeg` (mit `libx265` und WebP-Unterstützung), `rsync`,
  SSH-Zugang zum Host `strato` (siehe `~/.ssh/config`)
- Auf `strato`: Docker + Docker Compose, der User `olau` muss in der Gruppe
  `docker` sein

## Bedienung

### Deployment auf den vServer

```bash
make check     # prüft, ob Docker/Compose auf strato vorhanden sind
make deploy    # synct das Projekt nach ~/prod/SOHO und startet den Container (neu)
```

`deploy` ruft `check` automatisch vorher auf. Lokale Bild- und Log-Ordner
werden beim Sync nicht angefasst/gelöscht.

### Logs auf dem Server verfolgen

Der Container schreibt seine Ausgabe sowohl ins Docker-Log als auch nach
`~/prod/SOHO/logs/latest.log` (Volume-Mount). Live mitlesen, ohne sich
einzuloggen:

```bash
ssh strato 'tail -f ~/prod/SOHO/logs/latest.log'
```

Alternativ über Docker direkt auf dem Server:

```bash
ssh strato 'cd ~/prod/SOHO && docker compose logs -f'
```

### Zeitraffer erzeugen

```bash
make timelapse
```

Holt zunächst per `rsync` alle Bilder von `strato` nach `soho_c3_images/`
(Target `fetch-images`) und erzeugt anschließend
`timelapse/soho_c3_timelapse.mp4`.

Parameter lassen sich ohne Code-Änderung überschreiben, z. B.:

```bash
make timelapse TIMELAPSE_MAX_DURATION=5.0 TIMELAPSE_CRF=20
```

| Variable                   | Bedeutung                                              | Default      |
|----------------------------|---------------------------------------------------------|--------------|
| `TIMELAPSE_SCALE`          | Sekunden Video pro Sekunde Realzeit                      | `0.000555556` (30 Realminuten = 1 Videosekunde) |
| `TIMELAPSE_MIN_DURATION`   | minimale Frame-Dauer in Sekunden                         | `0.04`       |
| `TIMELAPSE_MAX_DURATION`   | maximale Frame-Dauer in Sekunden (deckelt große Lücken)  | `3.0`        |
| `TIMELAPSE_FPS`            | Ausgabe-Framerate                                        | `30`         |
| `TIMELAPSE_CRF`            | x265-Qualität (niedriger = besser/größer)                | `23`         |

## Projektstruktur

```
latest.py                   # Dauerlauf-Skript: lädt & archiviert Bilder
scripts/make_timelapse.py   # erzeugt die Zeitraffer-MP4
Dockerfile                  # Image für latest.py
docker-compose.yml          # Container-Betrieb (Volumes, Restart, Logging)
Makefile                    # deploy, check, fetch-images, timelapse
soho_c3_images/             # archivierte WebP-Bilder (lokal & remote)
logs/                       # Ausgabe des Skripts als Datei (remote)
timelapse/                  # generierte Zeitraffer-Videos (lokal)
```
