# ISS Visiting Vehicles

Tracks the spacecraft that visit the International Space Station, using
docking data from The Space Devs'
[Launch Library 2](https://thespacedevs.com/llapi) API:

- `iss-docking-events` exports every docking (dates, port, vehicle, agency,
  launch) to CSV or JSON. See [Docking events](#docking-events).
- `iss-docking-plot` charts port occupancy over time. See
  [Docking timeline](#docking-timeline).
- `iss-station-diagram` draws the station with the vehicles docked on any
  date. See [Station diagram](#station-diagram).
- `iss-animation` turns that diagram into a day-by-day video. See
  [Animation](#animation).

![ISS visiting vehicles on Dec. 15, 2026](docs/example_iss_status.png)

Requires [uv](https://docs.astral.sh/uv/). `uv run <command>` creates the
virtual environment and installs dependencies from `uv.lock` on first use.

## Docking events

`iss-docking-events` exports visiting-vehicle data from The Space Devs'
[Launch Library 2](https://thespacedevs.com/llapi) (LL2) `docking_events` API.
By default it lists every vehicle that was at the ISS during the past 12 months.
That includes vehicles that docked before the window and were still attached
when it started.

### Setup

1. Install [uv](https://docs.astral.sh/uv/) if you don't have it:
   `brew install uv` or `curl -LsSf https://astral.sh/uv/install.sh | sh`.
2. Get an LL2 API key from [The Space Devs](https://thespacedevs.com/llapi).
   The command works without one, but the anonymous rate limit is low.
3. Store the key in the macOS Keychain under the service name `spacedevs-ll2`.
   This prompts for the key, so it doesn't end up in your shell history:

   ```sh
   security add-generic-password -s spacedevs-ll2 -a "$USER" -w
   ```

   On other platforms, or to override the Keychain, set `LL2_API_KEY` instead:

   ```sh
   export LL2_API_KEY=your-key-here
   ```

### Running it

```sh
uv run iss-docking-events
```

This writes `docking_events.csv` to the current directory:

```
Docking events 2025-12-15 to 2026-12-15 from https://ll.thespacedevs.com
18 docking events written to docking_events.csv
```

More examples:

```sh
# A specific window
uv run iss-docking-events --start 2024-01-01 --end 2024-12-31

# A different file name
uv run iss-docking-events -o iss_2025.csv

# Full API records (every nested field) instead of a flat table
uv run iss-docking-events -o docking_events.json

# All space stations (ISS, Tiangong, ...) instead of only the ISS
uv run iss-docking-events --station-id 0

# Try it against the LL2 development server: sample data, no key needed
uv run iss-docking-events --dev
```

### Options

| Option | Default | Description |
| --- | --- | --- |
| `--start YYYY-MM-DD` | 12 months before `--end` | Start of the window (UTC). |
| `--end YYYY-MM-DD` | now | End of the window (UTC). |
| `--station-id N` | `4` (ISS) | LL2 space station id. `0` means all stations. |
| `-o`, `--output FILE` | `docking_events.csv` | `.json` writes the full API records; any other extension writes CSV. |
| `--dev` | off | Use `lldev.thespacedevs.com` instead of production. |
| `--offline` | off | Use only the cache. Makes no API requests. |
| `--refresh` | off | Ignore the cache and fetch everything again. |
| `--limits` | off | Show your API rate limit and current usage, then exit. |

### Output columns

| Column | Example | Notes |
| --- | --- | --- |
| `id` | `648` | LL2 docking event id |
| `docking` | `2026-12-01T07:54:00Z` | UTC |
| `departure` | `2026-11-20T17:05:00Z` | Empty if the vehicle is still docked |
| `days_docked` | `36.1` | Counted up to now for vehicles that are still docked |
| `station` | `International Space Station` | |
| `port` | `Unity nadir` | Docking or berthing port |
| `vehicle` | `Cygnus CRS NG-25 (S.S. James “Jim” A. Lovell)` | |
| `serial_number` | `C211` | Spacecraft serial, when LL2 has one |
| `vehicle_config` | `Cygnus XL` | Spacecraft model |
| `vehicle_type` | `Cargo Resupply` | Crew, cargo, etc. |
| `agency` | `Northrop Grumman Space Systems` | |
| `launch` | `Falcon 9 Block 5 \| Crew-12` | Launch that carried the vehicle |
| `launch_time` | `2026-02-13T10:15:56Z` | UTC; the animation starts the vehicle's arrival here |
| `mission_end` | `2026-10-08T15:34:00Z` | Landing or reentry, UTC; ends the departure slide |
| `flight_url` | `https://ll.thespacedevs.com/2.3.0/spacecraft_flights/901/?format=json` | LL2 record for the flight |

A reused spacecraft appears once per flight. For example, Cargo Dragon C211
has separate rows for its 2025 and 2026 missions.

### Caching

Events are cached in `docking_cache.json` in the current directory, so most
runs cost a single API request whatever the window:

- **First run:** fetches the window (about 2 requests for 12 months).
- **Later runs:** fetch only dockings since the last run, plus any vehicle that
  was still docked then, so its departure date gets filled in. Events that have
  docked and departed are never fetched again.
- **An earlier `--start`:** backfills only the missing stretch.
- **`--offline`:** writes the output from the cache alone, with no API requests.
  It stops with an error if the cache doesn't reach back to `--start`.
- **`--refresh`:** rebuilds the cache from scratch. LL2 sometimes corrects old
  records, for example a timestamp or a port name. Recent events (dockings in
  the last 30 days, and vehicles still docked) are checked on every run anyway,
  but older corrections only show up after a refresh.

Production, `--dev` and each `--station-id` get their own section of the
cache. Delete the file to start over.

### Rate limits and the dev server

- See your limit and current usage with:

  ```sh
  uv run iss-docking-events --limits
  ```

  ```
  API usage: 10 of 45 requests per 60 min
  ```

  This uses LL2's `api-throttle` endpoint, and checking doesn't count against
  your limit. Every run that makes requests prints the same line at the end.
  You can also query it directly:

  ```sh
  curl -s -H "Authorization: Token $(security find-generic-password -s spacedevs-ll2 -w)" \
    "https://ll.thespacedevs.com/2.3.0/api-throttle/?format=json"
  ```

  It returns `your_request_limit`, `limit_frequency_secs`, `current_use` and
  `next_use_secs` (seconds until the next request is allowed).
- If you hit the limit, the command stops with `Rate limited by the API`,
  writes nothing and leaves the cache unchanged. Wait `next_use_secs`, or use
  `--offline` to work from the cache in the meantime.
- `--dev` uses `lldev.thespacedevs.com`, which is meant for development. It
  holds only a small sample of data and doesn't accept production keys, so the
  command sends no key there.

### Troubleshooting

| Message | Fix |
| --- | --- |
| `No API key in Keychain service "spacedevs-ll2" or LL2_API_KEY` | Store the key (see [Setup](#setup)). Until then, the command runs at the anonymous rate limit. |
| `API request failed: 401` or `403` | The key is invalid or was revoked. Replace it with `security add-generic-password -U -s spacedevs-ll2 -a "$USER" -w`. |
| `Rate limited by the API` | Check `--limits` for when the next request is allowed, or run with `--offline`. |
| macOS asks to allow `security` to access the keychain | Click **Always Allow** so later runs don't ask again. |

## Docking timeline

`iss-docking-plot` turns the CSV from `iss-docking-events` into a chart of port
occupancy. There's one row per docking port, grouped into the US and Russian
segments, and one bar per vehicle stay. Bars are colored by agency, and every
bar is labeled with the vehicle's name.

![ISS visiting vehicles by docking port, Dec. 2025 to Dec. 2026](docs/example_docking_timeline.png)

```sh
uv run iss-docking-events        # writes docking_events.csv
uv run iss-docking-plot          # writes docking_timeline.png
```

More examples:

```sh
# Dark background
uv run iss-docking-plot --dark -o docking_timeline_dark.png

# A longer window: fetch it, then plot the same window
uv run iss-docking-events --start 2024-01-01 -o events_2024.csv
uv run iss-docking-plot -i events_2024.csv --start 2024-01-01 --title "ISS visiting vehicles, 2024–2026"

# Vector output for print or slides
uv run iss-docking-plot -o docking_timeline.svg
```

| Option | Default | Description |
| --- | --- | --- |
| `-i`, `--input FILE` | `docking_events.csv` | CSV from `iss-docking-events`. |
| `-o`, `--output FILE` | `docking_timeline.png` | `.png`, `.svg` or `.pdf`. |
| `--start YYYY-MM-DD` | 12 months before `--end` | Start of the chart window. |
| `--end YYYY-MM-DD` | now | End of the chart window. |
| `--dark` | off | Dark background. |
| `--title TEXT` | `ISS visiting vehicles by docking port` | Chart title. |

Reading the chart:

- **Colors:** SpaceX is blue, Roscosmos orange and Northrop Grumman green.
  Everything else (JAXA, Boeing, ESA…) is gray, because only three colors stay
  distinguishable for colorblind readers. The vehicle names on the bars tell
  them apart.
- **Edges:** a bar cut off at the left edge docked before the window. A bar
  that reaches the dashed **Today** line is still docked.
- **Repeated names:** when a Dragon moves from one port to another, each port
  gets its own bar.
- **Long windows:** the chart's window should match the data's window. Plotting
  a longer window than you fetched just leaves the early months empty. Over
  multi-year windows, the month ticks thin out to quarterly. A few very short
  stays may go unlabeled, and the footnote gives the count.

## Station diagram

`iss-station-diagram` draws the ISS with a spacecraft at every occupied port on
a given date. Empty ports aren't drawn. With `--template` it
draws the station with every port empty and labeled, as a base for your own
graphics.

![ISS visiting vehicles on Dec. 15, 2026](docs/example_iss_status.png)

```sh
uv run iss-docking-events                       # the diagram reads docking_events.csv
uv run iss-station-diagram                      # today -> iss_status_YYYY-MM-DD.png
uv run iss-station-diagram --date 2026-03-01    # any date the CSV covers
uv run iss-station-diagram --template           # blank template -> iss_template.png
uv run iss-station-diagram --light              # white background instead of black
```

The CSV has to cover the date you ask for. For dates more than a year back,
fetch them first, for example `uv run iss-docking-events --start 2024-01-01`.
LL2's records go back to the first docking, in Dec. 1998
(`--start 1998-11-01` fetches all of them in about 4 requests).

| Option | Default | Description |
| --- | --- | --- |
| `--date YYYY-MM-DD` | now | Show the station as it was on this date. |
| `--template` | off | Draw the blank template instead. |
| `-i`, `--input FILE` | `docking_events.csv` | CSV from `iss-docking-events`. |
| `-o`, `--output FILE` | `iss_status_<date>.png` or `iss_template.png` | Image to write. |
| `--light` | off | White background instead of black. |
| `--color-by mission\|agency` | `mission` | Color vehicles by mission type, or by agency like the timeline. |

### What's drawn

The station is drawn in code: no NASA artwork is used. It's a 3/4 schematic
on a black background, with forward to the right and zenith up, and sizes are
roughly to scale in meters. Only the pressurized modules are drawn. Kibo and
Tranquility appear faintly for context, and the truss and its solar arrays are
left out so they don't compete with the ports.

Today it shows the 8 ports that have been in use since Prichal arrived in Nov.
2021:

| Segment | Ports |
| --- | --- |
| US | Harmony forward, Harmony zenith, Harmony nadir, Unity nadir |
| Russian | Zvezda aft, Poisk zenith, Rassvet nadir, Prichal nadir |

Prichal's forward, aft and side ports are marked on the sphere but have never
been used.

**Earlier dates** show the station as it was then, from Zarya alone in 1998
onward. Each module appears on the day it arrived, and its ports with it. Ports
that no longer exist are drawn while they did:

| Port | Years | Now |
| --- | --- | --- |
| Unity forward | 1998–2001 | Destiny was added there |
| Destiny forward | 2001–2007 | Harmony was added there |
| Zarya nadir | 2000–2010 | Rassvet was added there |
| Pirs nadir | 2001–2021 | Pirs left; Nauka took its place |
| Nauka nadir | 2021 | Prichal was added there |

Pirs, Poisk and Prichal were delivered by modified Progress vehicles that stayed
attached at the new module's outer port, so LL2 lists those dockings at the
port underneath ("Zvezda nadir" and so on). They're shown at the new module's
outer port. The arrival and departure dates are in `MODULE_TIMELINE` in
`station.py`. Modules without docking ports for visiting vehicles (Quest,
Columbus, Leonardo, BEAM, Cupola) and the truss aren't drawn.

Each vehicle family has its own icon: Crew and Cargo Dragon, Cygnus (standard
and XL), Progress, Soyuz, HTV-X, Starliner and Dream Chaser. Anything else,
such as the Space Shuttle and ATV, gets a plain shape with its name until you
add an image for it.

Vehicles are color-coded by mission type: a small square in the color comes
before each vehicle's name, matching the legend. (Drawn icons are also filled
with it; your own images keep their colors.) Every crewed vehicle returns to
Earth, so three colors cover every case:

| Color | Mission type | Vehicles |
| --- | --- | --- |
| Blue | Crew, returns to Earth | Crew Dragon, Soyuz, Starliner, Space Shuttle |
| Green | Cargo, returns to Earth | Cargo Dragon, Dragon 1, Dream Chaser |
| Orange | Cargo, burns up on reentry | Progress, Cygnus, HTV, HTV-X, ATV |

Each label has up to three lines: the vehicle's name; its type, mission and
other names LL2 has (for example "Crew Dragon 2 · Crew-13 · C213", or just "95P",
the ISS flight number, under "Progress MS-34"); and when it docked, with the days
since. Anything the first line already says is left out, so "Soyuz MS" never
appears under "Soyuz MS-29", and a Soyuz often has no middle line at all.
Shuttles are labeled by orbiter and mission only: "Discovery" over "STS-133".

Each vehicle name is followed by a small flag for the operator's country,
taken from the LL2 agency. Flags are drawn for the US, Russia, Japan, the
European Union and China. Each module's name is followed by a smaller
greyscale flag for its owner. Zarya counts as US: it was built in Russia but
paid for and owned by NASA. Grey ZENITH, NADIR, AFT and FORWARD labels along the
edges show the station's orientation.

The type comes from the vehicle's name. A vehicle the command doesn't recognize
counts as crew if LL2 lists it as crewed, and is gray otherwise. Use
`--color-by agency` to color by agency instead, matching the timeline. The
legend lists only the colors used on that date.

![Blank ISS port template](docs/iss_template.png)

### Using your own vehicle artwork

Put a PNG for each vehicle you want to replace in a `vehicle_images/` folder in
the directory you run the commands from. They're picked up automatically; there's
no option to set. Each image
should have:

- a transparent background
- the vehicle lying horizontally, with its **docking end on the left**

The image is scaled so its width matches the vehicle's length, and rotated to
point away from whatever port it's docked at. Vehicles without an image keep
the drawn icon.

| File | Used for | Drawn length | Without it |
| --- | --- | --- | --- |
| `progress.png` | Every Progress | 7.3 m | drawn icon |
| `soyuz.png` | Every Soyuz | 7.3 m | drawn icon |
| `dragon.png` | Crew Dragon and Cargo Dragon (2019 on) | 6.4 m | drawn icon |
| `dragon-1.png` | The original cargo Dragon (2012–2020) | 6.1 m | `dragon.png` |
| `cygnus.png` | Every Cygnus | 7.5 m (8.8 m XL) | drawn icon |
| `htv.png` | The original HTV (2009–2020) | 9.8 m | `htv-x.png` |
| `htv-x.png` | HTV-X | 7.2 m | drawn icon |
| `atv.png` | ESA's ATV (2008–2014) | 10.3 m | plain shape |
| `space-shuttle.png` | Every Space Shuttle docking (1998–2011) | 14.1 m (belly to tail; 37 m long) | plain shape |
| `starliner.png` | Starliner | 5.0 m | drawn icon |
| `dream-chaser.png` | Dream Chaser | 11.2 m | drawn icon |

The shuttle docked using the docking port in its payload bay, so it sits across
the port rather than in line with it. Draw `space-shuttle.png` side-on with the nose on
the left and the payload bay facing up. The docking point is set in
`IMAGE_DOCK` in `station.py` as a fraction of the image, so if you replace the
art, check it still lands on the docking ring. When docked at a forward port,
the nose points zenith.

## Animation

`iss-animation` turns the station diagram into a video: 4 frames per day while
anything is moving, and 2 days per frame in between.

- **Arrivals:** each vehicle slides in from outside the frame, along its port's
  axis. The slide starts at launch, ends at docking and eases to a stop at the
  port.
- **Departures:** a vehicle slides back out from undocking until its mission
  ends (landing or reentry), capped at a week. If another vehicle is due at the
  same port, the departure is sped up so the port is clear before the newcomer
  appears.
- **Durations:** each slide is proportional to the real flight (a 3-hour Soyuz
  fast-track, a day for Dragon, 2–4 days for Progress, Cygnus and HTV-X),
  stretched 1.5× by default (`--motion-scale`) so it's easier to follow.
  Arrivals still end exactly at docking and departures start exactly at
  undocking. Every slide lasts at least 3 frames.
- **Port moves:** a vehicle moving to another port makes one continuous trip.
  It backs straight out until clear of the station, travels around the outside
  on a rounded path while turning to face the new port, then moves straight in.
  A move takes about an hour, so the clock slows down for it: it eases down to
  under a minute per frame, plays the move over 3 seconds (`--move-seconds`),
  then eases back up. While it's slowed, the title shows the UTC time.
- **Leaving and coming back:** a vehicle away for more than 12 hours before
  docking again, like Progress M1-4 flying free for 25 days in 2000 to make
  room for a Shuttle, slides out and back in instead of making a port move.
- **Fast-forward:** when nothing has moved for 2 days, the clock speeds up to
  2 days per frame (`--quiet-step`), easing in and out of it. The early years,
  with months between dockings, go by in about a minute.
- **Modules:** modules fly in and out the same way, starting with Zarya from
  the aft on Nov. 20, 1998. Zvezda also comes in from the aft, Unity, Destiny
  and Harmony from the front, and Rassvet and Nauka from below. Pirs, Poisk and
  Prichal arrive attached to the Progress that delivered them, and in July 2021
  Pirs leaves still attached to Progress MS-16. The ports appear with their
  module.
- **Labels:** a vehicle is labeled only while docked. Empty ports aren't drawn.
  A vehicle that moved ports keeps its original docking date and day count.

```sh
uv run iss-docking-events      # docking_events.csv, past 12 months
uv run iss-animation           # iss_animation.mp4
```

A recent year is about 1,300 frames, roughly 45 seconds at the default 30 fps.
The full history since 1998 is about 24,000 frames (13 minutes) and renders in
about 12 minutes on a 10-core Mac. More examples:

```sh
# The whole history: fetch every record, then animate from Zarya's launch
uv run iss-docking-events --start 1998-11-01
uv run iss-animation --start 1998-11-20 -o iss_animation_history.mp4

# Two weeks around Crew-9's move from Harmony forward to zenith
uv run iss-animation --start 2024-10-27 --end 2024-11-10 -o crew9_relocation.mp4

# Every frame a quarter day apart, with no fast-forward
uv run iss-animation --quiet-step 0

# No sliding: vehicles appear and vanish at docking and undocking
uv run iss-animation --no-motion

# Animated GIF (960 px wide by default)
uv run iss-animation -o iss_animation.gif

# Keep the PNG frames, e.g. to edit them
uv run iss-animation --frames frames/
```

| Option | Default | Description |
| --- | --- | --- |
| `--start YYYY-MM-DD[THH:MM]` | 12 months before `--end` | First frame, UTC. |
| `--end YYYY-MM-DD[THH:MM]` | today | Last frame, UTC. |
| `--step DAYS` | `0.25` | Days between frames while anything is moving. Fractions are allowed. |
| `--quiet-step DAYS` | `2` | Days between frames when nothing is moving. `0` always uses `--step`. |
| `--fps N` | `30` | Frames per second. |
| `--motion-scale X` | `1.5` | Slide length as a multiple of the real flight time. `1` is true to life. |
| `--move-seconds S` | `3` | How long each port move plays on screen. `0` turns off the slow motion. |
| `--no-motion` | off | Don't slide vehicles in and out. |
| `--hold SECONDS` | `2` | How long to hold the last frame. |
| `-o`, `--output FILE` | `iss_animation.mp4` | `.mp4` needs ffmpeg (`brew install ffmpeg`); `.gif` doesn't. |
| `--width PX` | 1920 (MP4), 960 (GIF) | Output width. |
| `--frames DIR` | none | Also keep the PNG frames in this folder. |
| `--light`, `--color-by` | | Same as `iss-station-diagram`. |

The legend lists every mission type that appears anywhere in the animation, so
it doesn't flicker as vehicles come and go. The CSV has to cover the whole
window. If it has no dockings before `--start`, the command warns you to fetch
more.

## Notes

- Docking data comes from The Space Devs' Launch Library 2, a community-maintained
  database. Occasional gaps or corrections upstream show up here too; see
  [Caching](#caching) for picking up corrections.
- The station diagram and vehicle icons are drawn in code and are schematic,
  not to exact scale.

## License

GPL-3.0. See [LICENSE](LICENSE).
