"""Animate the ISS station diagram over time, from the docking events CSV.

Each frame is the iss-station-diagram view at that moment (4 frames a day by
default). Vehicles slide in from outside the frame between launch and docking,
easing to a stop at their port, and slide back out between undocking and the
end of their mission (landing or reentry, capped at a week). A vehicle moving to
another port slides out of one and into the other. Writes an MP4 (needs ffmpeg)
or, if the output ends in .gif, an animated GIF.
"""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image
from tqdm import tqdm

from . import station

_job = {}  # per-worker settings, set by _init
MAX_DEPARTURE = timedelta(days=7)    # some vehicles fly free for weeks after leaving; don't drag it out
DEFAULT_DEPARTURE = timedelta(days=1)  # when LL2 has no mission end
# Back at a port more than this long after undocking (Progress M1-4 flew free for 25 days in 2000
# to make room for a Shuttle): animate it as leaving and coming back, not as one port move.
FREE_FLIGHT = timedelta(hours=12)
FREE_FLIGHT_SLIDE = timedelta(days=3)  # longest the leave and the return each take on screen
QUIET_PAD = timedelta(days=2)          # normal speed this long before and after anything moves


def build_motions(rows, min_motion, scale=1.0):
    """For each visit: when its arrival and departure slides (or port move) start and end."""
    rows = [r for r in rows if r.get('docking')]
    by_flight = {}
    for r in rows:
        if r.get('flight_url'):
            by_flight.setdefault(r['flight_url'], []).append(r)
    motions = []
    for r in rows:
        docked = station.parse_time(r['docking'])
        departed = station.parse_time(r.get('departure'))
        legs = sorted(by_flight.get(r.get('flight_url'), [r]), key=lambda x: x['docking'])
        before = [x for x in legs if x['docking'] < r['docking']]
        after = [x for x in legs if x['docking'] > r['docking']]
        # Arrival: from launch, or from leaving the previous port if this is a relocation.
        prev_left = station.parse_time(before[-1].get('departure')) if before else None
        relocating = bool(prev_left and docked - prev_left <= FREE_FLIGHT)
        returning = bool(prev_left and not relocating)   # back after flying free
        if returning:
            start = docked - min((docked - prev_left) / 2, FREE_FLIGHT_SLIDE)
        elif relocating:
            start = station.parse_time(before[-1]['departure'])
        elif r.get('launch_time'):
            start = station.parse_time(r['launch_time'])
        else:
            start = None
        port = station.resolve_port(r['port'], docked)
        if relocating:
            # One continuous trip from the old port to this one, in real time.
            source = station.resolve_port(before[-1]['port'], station.parse_time(before[-1]['docking']))
            motions.append({'row': r, 'port': port, 'mode': 'move', 'from_port': source, 'start': start,
                            'end': max(docked, start + timedelta(minutes=1))})
        elif returning:
            motions.append({'row': r, 'port': port, 'mode': 'in', 'start': start, 'end': docked})
        elif start is not None:
            span = max((docked - start) * scale, min_motion)
            motions.append({'row': r, 'port': port, 'mode': 'in', 'start': docked - span, 'end': docked})
        # Departure: until the end of the mission. A move to another port is the next leg's 'move'.
        next_docked = station.parse_time(after[0]['docking']) if after else None
        if departed and next_docked and next_docked - departed > FREE_FLIGHT:
            # Flies free, then comes back (the next leg's 'in').
            span = max(min((next_docked - departed) / 2, FREE_FLIGHT_SLIDE), min(min_motion, (next_docked - departed) / 2))
            motions.append({'row': r, 'port': port, 'mode': 'out', 'start': departed, 'end': departed + span})
        elif departed and not after:
            mission_end = station.parse_time(r.get('mission_end'))
            end = mission_end if mission_end and mission_end > departed else departed + DEFAULT_DEPARTURE
            end = min(end, departed + MAX_DEPARTURE)
            span = max((end - departed) * scale, min_motion)
            motions.append({'row': r, 'port': port, 'mode': 'out', 'start': departed, 'end': departed + span})
    return clear_port_traffic(motions, min_motion)


def clear_port_traffic(motions, min_motion):
    """Keep a departing vehicle out of the way of the next arrival at the same port: its exit
    slide is sped up to finish before the newcomer appears. If they are too close for both to
    take min_motion, the time between undocking and docking is split between them."""
    arrivals = sorted((m for m in motions if m['mode'] in ('in', 'move')), key=lambda m: m['start'])
    for out in (m for m in motions if m['mode'] == 'out'):
        nxt = next((a for a in arrivals if a['port'] == out['port'] and a['end'] > out['start']
                    and a['start'] < out['end']), None)
        if nxt is None:
            continue
        if nxt['start'] - out['start'] >= min_motion:
            out['end'] = nxt['start']
        else:
            mid = out['start'] + (nxt['end'] - out['start']) / 2
            out['end'] = max(mid, out['start'] + timedelta(minutes=1))
            if nxt['mode'] == 'in':
                nxt['start'] = max(nxt['start'], out['end'])
    return motions


CARRIER_WINDOW = timedelta(hours=2)


def build_module_flights(motions, min_motion, scale=1.0):
    """When each module flies in or out. A module that a Progress delivered or took away (its port
    is on the module, and it docked or left at the same time) shares that Progress's motion."""
    flights = []
    for groups, mode, when, other, direction, not_before in station.MODULE_FLIGHTS:
        carrier = next((m for m in motions if m['mode'] == mode and m['port'] in station.PORT_HOST
                        and station.PORT_HOST[m['port']] in groups
                        and abs((m['end'] if mode == 'in' else m['start']) - when) <= CARRIER_WINDOW), None)
        if carrier:
            start, end = carrier['start'], carrier['end']
        elif mode == 'in':
            start, end = when - max((when - other) * scale, min_motion), when
            start = max(start, not_before) if not_before else start
        else:
            start, end = when, when + max((other - when) * scale, min_motion)
        flights.append({'groups': groups, 'mode': mode, 'start': start, 'end': end, 'direction': direction,
                        'carrier': carrier})
    return flights


def modules_at(flights, moving, when):
    """Module groups mid-flight at `when`, for station.render_image."""
    out = []
    for f in flights:
        if not (f['start'] <= when < f['end']):
            continue
        p = (when - f['start']) / (f['end'] - f['start'])
        carrier = f['carrier'] and next((m for m in moving if m['visit'] is f['carrier']['row']), None)
        out.append({'groups': f['groups'], 'mode': f['mode'], 'direction': f['direction'], 'carrier': carrier,
                    'out': (1 - p) ** 3 if f['mode'] == 'in' else p ** 3})
    return out


RAMP = 0.4  # near a slowed-down stretch, each step is at most this fraction of the time still to go


def timeline(start, end, step, slow, quiet=None, busy=()):
    """Frame times from start to end, `step` apart, except inside each (begin, finish, fine_step) in
    `slow`, where frames are fine_step apart. The step shrinks and grows smoothly on either side,
    so the clock eases into and out of slow motion instead of jumping. With `quiet`, frames are
    that far apart outside the (begin, finish) stretches in `busy` (when something is moving), and
    `step` apart inside them, easing between the two the same way. Returns (time, step) pairs."""
    slow = list(slow) + [(b, f, step) for b, f in busy] if quiet and quiet > step else slow
    top = quiet if quiet and quiet > step else step

    def allowed(t):
        best = top
        for begin, finish, fine in slow:
            gap = (begin - t) if t < begin else (t - finish) if t > finish else timedelta(0)
            best = min(best, fine + gap * RAMP)
        return best
    frames, t = [], start
    while t <= end:
        here = allowed(t)
        frames.append((t, here))
        # Look ahead so the step never jumps past the start of a slow stretch.
        t += min(here, allowed(t + here))
    return frames


def moving_at(motions, when):
    """Vehicles mid-slide at `when`, for station.render_image."""
    out = []
    for m in motions:
        if not (m['start'] <= when < m['end']):
            continue
        port = m['port']
        if port not in station.PORTS:
            continue
        p = (when - m['start']) / (m['end'] - m['start'])
        visit = m['row']
        if m['mode'] == 'move':
            if m['from_port'] in station.PORTS:
                out.append({'port': port, 'from_port': m['from_port'], 'mode': 'move', 'progress': p,
                            'visit': visit})
            continue
        # Ease out when arriving (decelerate to the port); ease in when leaving.
        fraction = (1 - p) ** 3 if m['mode'] == 'in' else p ** 3
        out.append({'port': port, 'mode': m['mode'], 'out': fraction, 'visit': visit})
    return out


def _init(job):
    _job.update(job)


def _render_frame(args):
    index, (when, step) = args
    occupancy, _ = station.occupancy_on(_job['rows'], when)
    moving = moving_at(_job['motions'], when)
    fmt = '%b %-d, %Y %H:%M UTC' if step < timedelta(hours=1) else '%b %-d, %Y'
    img = station.render_image(occupancy, f'ISS visiting vehicles on {when.strftime(fmt)}', _job['theme'],
                               _job['images'], color_by=_job['color_by'], legend=_job['legend'],
                               moving=moving, when=when, flying=modules_at(_job['flights'], moving, when))
    width = _job['width']
    if width and width != img.width:
        height = round(img.height * width / img.width / 2) * 2   # even, for H.264
        img = img.resize((width, height), Image.LANCZOS)
    path = Path(_job['dir']) / f'frame_{index:05d}.png'
    img.save(path)
    return path


def parse_date(s):
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)


def main(argv=None):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('-i', '--input', type=Path, default=Path('docking_events.csv'),
                    help='CSV from iss-docking-events (default: docking_events.csv)')
    ap.add_argument('-o', '--output', type=Path, default=Path('iss_animation.mp4'),
                    help='.mp4 (needs ffmpeg) or .gif (default: iss_animation.mp4)')
    ap.add_argument('--start', type=parse_date, help='first day, YYYY-MM-DD or YYYY-MM-DDTHH:MM in UTC (default: 12 months before --end)')
    ap.add_argument('--end', type=parse_date, help='last day, YYYY-MM-DD or YYYY-MM-DDTHH:MM in UTC (default: today)')
    ap.add_argument('--step', type=float, default=0.25,
                    help='days between frames; fractions allowed (default: 0.25, i.e. 4 frames a day)')
    ap.add_argument('--fps', type=float, default=30, help='frames per second (default: 30)')
    ap.add_argument('--motion-scale', type=float, default=1.5,
                    help='stretch each slide to this multiple of the real flight time (default: 1.5)')
    ap.add_argument('--move-seconds', type=float, default=3,
                    help='slow the clock so each port move takes this long on screen (default: 3; 0 = no slowing)')
    ap.add_argument('--quiet-step', type=float, default=2,
                    help='days per frame while nothing is moving (default: 2; 0 = always --step)')
    ap.add_argument('--no-motion', action='store_true',
                    help="don't slide vehicles in and out; they appear and vanish at docking and undocking")
    ap.add_argument('--hold', type=float, default=2, help='seconds to hold the last frame (default: 2)')
    ap.add_argument('--width', type=int, help='output width in pixels (default: 1920 for MP4, 960 for GIF)')
    ap.add_argument('--frames', type=Path, help='also keep the PNG frames in this folder')
    ap.add_argument('--workers', type=int, default=os.cpu_count(), help='parallel render processes')
    ap.add_argument('--light', action='store_true', help='white background instead of black')
    ap.add_argument('--color-by', choices=('mission', 'agency'), default='mission')
    args = ap.parse_args(argv)

    gif = args.output.suffix.lower() == '.gif'
    if not gif and not shutil.which('ffmpeg'):
        sys.exit('ffmpeg not found. Install it (brew install ffmpeg) or write a .gif instead.')
    if not args.input.exists():
        sys.exit(f'{args.input} not found. Run iss-docking-events first.')
    end = args.end or now
    start = args.start or end - timedelta(days=365)
    step = timedelta(days=max(args.step, 1 / 1440))
    rows = station.load_visits(args.input)
    earliest = min((station.parse_time(r['docking']) for r in rows if r['docking']), default=None)
    if earliest is None or earliest > start:
        print(f'Warning: {args.input} has no dockings before {start:%Y-%m-%d}; early frames may be missing '
              f'vehicles. Fetch more with: iss-docking-events --start {start:%Y-%m-%d}', file=sys.stderr)

    frames_dir = args.frames or Path(tempfile.mkdtemp(prefix='iss_frames_'))
    frames_dir.mkdir(parents=True, exist_ok=True)
    # Slides last at least 3 frames, so a 3-hour Soyuz approach is still visible.
    motions = [] if args.no_motion else build_motions(rows, 3 * step, args.motion_scale)
    flights = [] if args.no_motion else build_module_flights(motions, 3 * step, args.motion_scale)
    # Port moves take about an hour: slow the clock through each so it plays for --move-seconds.
    slow = []
    if args.move_seconds > 0:
        for m in motions:
            if m['mode'] == 'move' and m['end'] > start and m['start'] < end:
                fine = (m['end'] - m['start']) / max(1, args.move_seconds * args.fps)
                if fine < step:
                    slow.append((m['start'], m['end'], fine))
    quiet = timedelta(days=args.quiet_step) if args.quiet_step > 0 else None
    busy = [(m['start'] - QUIET_PAD, m['end'] + QUIET_PAD) for m in motions + flights]
    frames = timeline(start, end, step, slow, quiet, busy)
    days = [when for when, _ in frames]

    # One legend for the whole animation: every vehicle that appears in any frame.
    legend, skipped = {}, set()
    for when in days:
        occupancy, skip = station.occupancy_on(rows, when)
        legend.update({v['id']: v for v in occupancy.values()})
        skipped.update(skip)
    for s in sorted(skipped):
        print(f'Skipped (port not on the station then): {s}', file=sys.stderr)

    if not args.no_motion and rows and not any(r.get('launch_time') for r in rows):
        print(f'Warning: {args.input} has no launch times, so vehicles will appear at docking instead of '
              'sliding in. Run iss-docking-events to refresh it.', file=sys.stderr)
    job = {'rows': rows, 'motions': motions, 'flights': flights,
           'theme': 'light' if args.light else 'black', 'color_by': args.color_by,
           'images': station.vehicle_images_dir(),
           'legend': list(legend.values()), 'width': args.width or (960 if gif else 1920), 'dir': str(frames_dir)}
    fmt = '%b %-d, %Y %H:%M UTC' if step < timedelta(hours=1) else '%b %-d, %Y'
    extra = f' ({len(slow)} port move{"s" * (len(slow) != 1)} in slow motion)' if slow else ''
    print(f'Rendering {len(days)} frames, {start:{fmt}} to {end:{fmt}}{extra}')
    try:
        with ProcessPoolExecutor(max_workers=args.workers, initializer=_init, initargs=(job,)) as pool:
            paths = list(tqdm(pool.map(_render_frame, enumerate(frames), chunksize=4), total=len(days),
                              unit='frame'))
        if gif:
            frames = [Image.open(p).convert('P', palette=Image.ADAPTIVE, colors=128) for p in paths]
            durations = [round(1000 / args.fps)] * len(frames)
            durations[-1] += round(args.hold * 1000)
            frames[0].save(args.output, save_all=True, append_images=frames[1:], duration=durations, loop=0,
                           optimize=True)
        else:
            subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-framerate', str(args.fps),
                            '-i', str(frames_dir / 'frame_%05d.png'),
                            '-vf', f'tpad=stop_mode=clone:stop_duration={args.hold}',
                            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-crf', '20', '-movflags', '+faststart',
                            str(args.output)], check=True)
    finally:
        if not args.frames:
            shutil.rmtree(frames_dir, ignore_errors=True)
    seconds = len(days) / args.fps + args.hold
    print(f'{len(days)} frames ({seconds:.0f} s at {args.fps:g} fps) written to {args.output}')


if __name__ == '__main__':
    main()
