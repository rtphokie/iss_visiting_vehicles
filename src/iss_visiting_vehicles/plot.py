"""Plot ISS docking-port occupancy from the CSV written by iss-docking-events.

One row per docking port, one bar per vehicle stay, colored by agency.
"""
import argparse
import csv
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import matplotlib

matplotlib.use('Agg')
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch

# Validated categorical slots 1-3 (all-pairs safe in light and dark); every other
# agency folds into a neutral "Other". Identity is never color-alone: every bar is labeled.
THEMES = {
    'light': {'surface': '#ffffff', 'ink': '#191919', 'ink2': '#666666', 'grid': '#e7e7e7',
              'axis': '#c2c2c2', 'series': ['#257de0', '#f47230', '#00b894'], 'other': '#a8a8a8'},
    'dark': {'surface': '#191919', 'ink': '#efefef', 'ink2': '#9c9c9c', 'grid': '#303030',
             'axis': '#474747', 'series': ['#338ced', '#e76624', '#00a888'], 'other': '#6e6e6e'},
}
AGENCIES = [  # (legend name, substring match on the LL2 agency name), in slot order
    ('SpaceX', 'spacex'),
    ('Roscosmos', 'roscosmos'),
    ('Northrop Grumman', 'northrop'),
]
SEGMENTS = [
    ('US segment', ('Harmony', 'Unity', 'Tranquility', 'Destiny', 'Node')),
    ('Russian segment', ('Prichal', 'Rassvet', 'Poisk', 'Zvezda', 'Nauka', 'Pirs', 'Zarya')),
]
PORT_ORDER = ['forward', 'zenith', 'nadir', 'aft', 'port', 'starboard']

FONT = ['Helvetica Neue', 'Helvetica', 'Arial', 'DejaVu Sans']
DPI = 200
LANE_IN = 0.46         # height of one port row
BAR_FRAC = 0.30        # bar height as a fraction of a lane
RADIUS_PX = 4 * DPI / 96   # 4 CSS px rounded ends at this resolution


def parse_time(s):
    return datetime.fromisoformat(s.replace('Z', '+00:00')) if s else None


def parse_date(s):
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)


def agency_slot(name):
    low = (name or '').lower()
    for i, (_, key) in enumerate(AGENCIES):
        if key in low:
            return i
    return None


def short_name(vehicle):
    """'Cygnus CRS NG-25 (S.S. James "Jim" A. Lovell)' -> 'Cygnus CRS NG-25'."""
    return re.sub(r'\s*\(.*\)\s*$', '', vehicle or '?')


def segment_of(port):
    module = (port or '').split(' ')[0]
    for i, (_, modules) in enumerate(SEGMENTS):
        if module in modules:
            return i
    return len(SEGMENTS)


def port_key(port):
    words = (port or '').split(' ')
    side = words[-1].lower() if len(words) > 1 else ''
    return (segment_of(port), words[0], PORT_ORDER.index(side) if side in PORT_ORDER else 99, port)


def load(path, start, end, now):
    stays = []
    with open(path, newline='') as f:
        for row in csv.DictReader(f):
            docked, departed = parse_time(row['docking']), parse_time(row['departure'])
            if not docked:
                continue
            until = departed or now
            if until < start or docked > end:
                continue
            stays.append({'port': row['port'] or 'Unknown port', 'name': short_name(row['vehicle']),
                          'docked': docked, 'until': until, 'still_docked': departed is None,
                          'slot': agency_slot(row['agency'])})
    return stays


def layout_rows(stays):
    """Rows top to bottom: a heading row per segment, then its ports."""
    rows, current = [], None
    for port in sorted({s['port'] for s in stays}, key=port_key):
        seg = segment_of(port)
        if seg != current:
            rows.append(('heading', SEGMENTS[seg][0] if seg < len(SEGMENTS) else 'Other'))
            current = seg
        rows.append(('port', port))
    return rows


def plot(stays, start, end, now, out, theme_name, title):
    t = THEMES[theme_name]
    plt.rcParams.update({'font.family': 'sans-serif', 'font.sans-serif': FONT, 'font.size': 9,
                         'text.color': t['ink'], 'axes.labelcolor': t['ink2'],
                         'xtick.color': t['ink2'], 'ytick.color': t['ink']})
    rows = layout_rows(stays)
    top_in, bottom_in, left_in, right_in, width_in = 1.25, 0.95, 1.55, 0.35, 12.0
    height_in = top_in + bottom_in + LANE_IN * len(rows)
    fig = plt.figure(figsize=(width_in, height_in), dpi=DPI, facecolor=t['surface'])
    ax = fig.add_axes([left_in / width_in, bottom_in / height_in,
                       1 - (left_in + right_in) / width_in, LANE_IN * len(rows) / height_in])
    ax.set_facecolor(t['surface'])
    x0, x1 = mdates.date2num(start), mdates.date2num(end)
    ax.set_xlim(x0, x1)
    ax.set_ylim(len(rows) - 0.5, -0.5)

    # Recessive chrome: monthly hairlines, no frame except a baseline.
    months = (end - start).days / 30.4
    yearly = months > 96
    if yearly:
        ax.xaxis.set_major_locator(mdates.YearLocator(1 if months <= 180 else 2))
        ax.xaxis.set_major_formatter(mdates.DateFormatter('%Y'))
    else:
        step = 1 if months <= 18 else 3 if months <= 48 else 6
        ax.xaxis.set_major_locator(mdates.MonthLocator(bymonth=range(1, 13, step)))
        ax.xaxis.set_major_formatter(mdates.DateFormatter('%b'))
    ax.grid(axis='x', color=t['grid'], linewidth=0.6)
    ax.set_axisbelow(True)
    for side in ('top', 'right', 'left'):
        ax.spines[side].set_visible(False)
    ax.spines['bottom'].set_color(t['axis'])
    ax.tick_params(axis='x', length=0, pad=6)
    ax.tick_params(axis='y', length=0, pad=8)
    # Year under the first tick and under each January.
    for tick in ([] if yearly else ax.xaxis.get_major_locator()()):
        d = mdates.num2date(tick)
        if d.month == 1 or tick == ax.xaxis.get_major_locator()()[0]:
            ax.annotate(f'{d:%Y}', (tick, 0), xycoords=('data', 'axes fraction'), xytext=(0, -24),
                        textcoords='offset points', ha='center', va='top', color=t['ink2'], fontsize=8)

    port_rows = {name: i for i, (kind, name) in enumerate(rows) if kind == 'port'}
    ax.set_yticks(list(port_rows.values()), list(port_rows))
    for i, (kind, name) in enumerate(rows):
        if kind == 'heading':
            ax.annotate(name.upper(), (0, i + 0.15), xycoords=('axes fraction', 'data'),
                        xytext=(-left_in * 72 + 10, 0), textcoords='offset points', ha='left', va='center',
                        fontsize=7.5, fontweight='bold', color=t['ink2'])
            if i:
                ax.axhline(i - 0.5, color=t['grid'], linewidth=0.8)

    # Rounded ends need equal pixel radii on both axes: convert 4px into each axis' data units.
    bbox = ax.get_window_extent()
    days_per_px = (x1 - x0) / bbox.width
    lanes_per_px = len(rows) / bbox.height
    bar_h = BAR_FRAC
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    taken = {}  # (row, 'above'|'below') -> right edge (px) of the last label placed there
    unlabeled = 0

    for s in sorted(stays, key=lambda s: s['docked']):
        y = port_rows[s['port']]
        a, b = mdates.date2num(s['docked']), mdates.date2num(s['until'])
        color = t['series'][s['slot']] if s['slot'] is not None else t['other']
        ax.add_patch(FancyBboxPatch(
            (a, y - bar_h / 2), b - a, bar_h,
            boxstyle=f'round,pad=0,rounding_size={RADIUS_PX * days_per_px}',
            mutation_aspect=lanes_per_px / days_per_px,
            facecolor=color, edgecolor=t['surface'], linewidth=0.8, clip_on=True))
        # Label above the bar at its visible start, else below it, else leave it unlabeled.
        lx = max(a, x0) + 2 * days_per_px
        text = ax.text(lx, 0, s['name'], ha='left', fontsize=8, color=t['ink'])
        for side, ty, va in (('above', y - bar_h / 2 - 0.04, 'bottom'), ('below', y + bar_h / 2 + 0.04, 'top')):
            text.set(x=lx, y=ty, va=va, ha='left')
            ext = text.get_window_extent(renderer)
            if ext.x1 > bbox.x1:  # near the right edge: right-align to the bar's visible end
                text.set(x=min(b, x1) - 2 * days_per_px, ha='right')
                ext = text.get_window_extent(renderer)
            if ext.x0 >= taken.get((y, side), -1) + 6:
                taken[(y, side)] = ext.x1
                break
        else:
            text.remove()
            unlabeled += 1

    if x0 <= mdates.date2num(now) <= x1:
        ax.axvline(now, color=t['ink2'], linewidth=0.9, linestyle=(0, (3, 2)))
        ax.annotate('Today', (now, 1), xycoords=('data', 'axes fraction'), xytext=(0, 4),
                    textcoords='offset points', ha='center', va='bottom', fontsize=8, color=t['ink2'])

    # Title, subtitle and legend, left-aligned with the port labels.
    lx = 10 / 72 / width_in
    fig.text(lx, 1 - 0.28 / height_in, title, fontsize=14, fontweight='bold', va='top')
    fig.text(lx, 1 - 0.58 / height_in,
             f'{start:%b %-d, %Y} – {end:%b %-d, %Y}  ·  one bar per stay, colored by agency  ·  '
             'Source: The Space Devs, Launch Library 2', fontsize=9, color=t['ink2'], va='top')
    present = sorted({s['slot'] for s in stays}, key=lambda v: 99 if v is None else v)
    x, y = lx, 1 - 0.92 / height_in
    for slot in present:
        name = AGENCIES[slot][0] if slot is not None else 'Other agencies'
        color = t['series'][slot] if slot is not None else t['other']
        fig.patches.append(FancyBboxPatch((x, y - 0.035 / height_in), 0.12 / width_in, 0.1 / height_in,
                                          boxstyle='round,pad=0,rounding_size=0.002',
                                          transform=fig.transFigure, facecolor=color, edgecolor='none'))
        label = fig.text(x + 0.17 / width_in, y + 0.015 / height_in, name, fontsize=9, color=t['ink2'],
                         va='center')
        x = label.get_window_extent(renderer).x1 / fig.bbox.width + 0.25 / width_in
    note = 'Bars cut off at the left edge docked before the window. Bars that reach Today are still docked.'
    if unlabeled:
        note += (f' {unlabeled} short stay{"s" if unlabeled > 1 else ""} left unlabeled for space; '
                 'use a shorter window or see the CSV.')
    fig.text(lx, 0.12 / height_in, note, fontsize=8, color=t['ink2'], va='bottom')

    fig.savefig(out, facecolor=t['surface'])
    plt.close(fig)


def main(argv=None):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('-i', '--input', type=Path, default=Path('docking_events.csv'),
                    help='CSV from iss-docking-events (default: docking_events.csv)')
    ap.add_argument('-o', '--output', type=Path, default=Path('docking_timeline.png'),
                    help='image to write; .png, .svg or .pdf (default: docking_timeline.png)')
    ap.add_argument('--start', type=parse_date, help='window start, YYYY-MM-DD (default: 12 months before --end)')
    ap.add_argument('--end', type=parse_date, help='window end, YYYY-MM-DD (default: now)')
    ap.add_argument('--dark', action='store_true', help='dark background')
    ap.add_argument('--title', default='ISS visiting vehicles by docking port')
    args = ap.parse_args(argv)
    end = args.end or now
    start = args.start or end - timedelta(days=365)

    if not args.input.exists():
        sys.exit(f'{args.input} not found. Run iss-docking-events first.')
    stays = load(args.input, start, end, now)
    if not stays:
        sys.exit(f'No docking events in {args.input} between {start:%Y-%m-%d} and {end:%Y-%m-%d}.')
    plot(stays, start, end, now, args.output, 'dark' if args.dark else 'light', args.title)
    print(f'{len(stays)} stays across {len({s["port"] for s in stays})} ports written to {args.output}')


if __name__ == '__main__':
    main()
