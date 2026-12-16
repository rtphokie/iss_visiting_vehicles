"""Draw an ISS docking-port diagram: a blank template, or the station on a given date.

The station is drawn in code (no NASA artwork) as a 3/4 schematic: x points
forward (right), z to zenith (up) and y to starboard (up and to the left, at
half scale), so the truss runs through empty space instead of across the
nadir ports. Sizes are approximate, in meters. The background is black by
default; --light gives a white one.

Vehicles come from the CSV written by iss-docking-events. Each family has a
drawn icon in its mission color. Any PNGs found in ./vehicle_images replace
those icons (dragon.png, progress.png, space-shuttle.png and so on; see the
README): transparent background, docking end on the LEFT, vehicle extending right.

Vehicles are colored by mission type by default: crewed (all return to Earth),
cargo that returns to Earth, and cargo that burns up on reentry. --color-by
agency colors them by agency instead, like the timeline.
"""
import argparse
import csv
import math
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from PIL import Image, ImageDraw, ImageFont

from .plot import AGENCIES, THEMES, agency_slot, short_name

SS = 2            # supersampling factor for anti-aliasing
SCALE = 24        # output pixels per meter
ANGLE = math.radians(150)  # projection of the y (starboard) axis: up and to the left
DEPTH = 0.6                # and its foreshortening

# --- Geometry (meters; x forward, y starboard, z zenith) ---------------------

# (name, start, end, diameter). Pressurized modules on the main stack.
MODULES = [  # (label, start, end, diameter, group): groups arrive and leave together (MODULE_TIMELINE)
    ('Zvezda', (-36.0, 0, 0), (-24.0, 0, 0), 4.15, 'Zvezda'),
    ('', (-24.0, 0, 0), (-23.2, 0, 0), 2.9, 'Zvezda'),
    ('Zarya', (-20.9, 0, 0), (-10.6, 0, 0), 4.1, 'Zarya'),
    ('', (-10.6, 0, 0), (-8.3, 0, 0), 2.9, 'Zarya'),
    ('', (-8.3, 0, 0), (-6.3, 0, 0), 1.9, 'Unity'),           # PMA-1
    ('Unity', (-6.3, 0, 0), (-0.8, 0, 0), 4.57, 'Unity'),
    ('', (-0.8, 0, 0), (1.2, 0, 0), 1.9, 'PMA-2@Unity'),      # PMA-2 on Unity, 1998-2001
    ('Destiny', (-0.8, 0, 0), (7.7, 0, 0), 4.27, 'Destiny'),
    ('', (7.7, 0, 0), (9.7, 0, 0), 1.9, 'PMA-2@Destiny'),     # PMA-2 on Destiny, 2001-2007
    ('Harmony', (7.7, 0, 0), (14.9, 0, 0), 4.4, 'Harmony'),
    ('', (14.9, 0, 0), (16.9, 0, 0), 1.9, 'PMA-2'),           # PMA-2 on Harmony, since 2007
    ('', (16.9, 0, 0), (17.3, 0, 0), 1.6, 'PMA-2'),           # IDA-2 (2016); drawn with PMA-2
    ('', (11.3, 0, 2.2), (11.3, 0, 4.2), 1.9, 'PMA-3'),       # PMA-3 on Harmony zenith, since 2017
    ('', (11.3, 0, 4.2), (11.3, 0, 4.6), 1.6, 'PMA-3'),       # IDA-3 (2019); drawn with PMA-3
    ('Poisk', (-22.1, 0, 1.2), (-22.1, 0, 5.3), 2.55, 'Poisk'),
    ('Pirs', (-22.1, 0, -1.2), (-22.1, 0, -6.1), 2.55, 'Pirs'),
    ('Nauka', (-22.1, 0, -1.2), (-22.1, 0, -14.2), 4.25, 'Nauka'),
    ('Rassvet', (-9.4, 0, -1.45), (-9.4, 0, -7.45), 2.35, 'Rassvet'),
]
SPHERES = [  # (name, center, radius, group): Zvezda's forward node and Prichal
    ('', (-22.1, 0, 0), 1.25, 'Zvezda'),
    ('Prichal', (-22.1, 0, -15.9), 1.65, 'Prichal'),
]
# Drawn faintly behind everything, for context: not docking ports.
CONTEXT_MODULES = [
    ('Tranquility', (-3.55, -2.3, 0), (-3.55, -9.0, 0), 4.48, 'Tranquility'),
    ('Kibo', (11.3, -2.2, 0), (11.3, -13.4, 0), 4.4, 'Kibo'),
]

# Ports: LL2 name -> (position, outward direction). The eight in use today come first.
PORTS = {
    'Harmony forward': ((17.3, 0, 0), (1, 0, 0)),
    'Harmony zenith': ((11.3, 0, 4.6), (0, 0, 1)),
    'Harmony nadir': ((11.3, 0, -2.2), (0, 0, -1)),
    'Unity nadir': ((-3.55, 0, -2.29), (0, 0, -1)),
    'Zvezda aft': ((-36.0, 0, 0), (-1, 0, 0)),
    'Poisk zenith': ((-22.1, 0, 5.3), (0, 0, 1)),
    'Rassvet nadir': ((-9.4, 0, -7.45), (0, 0, -1)),
    'Prichal nadir': ((-22.1, 0, -17.55), (0, 0, -1)),
    # Ports that existed only for a while (see PORT_HOST).
    'Unity forward': ((1.2, 0, 0), (1, 0, 0)),
    'Destiny forward': ((9.7, 0, 0), (1, 0, 0)),
    'Zarya nadir': ((-9.4, 0, -1.45), (0, 0, -1)),
    'Pirs nadir': ((-22.1, 0, -6.1), (0, 0, -1)),
    'Nauka nadir': ((-22.1, 0, -14.2), (0, 0, -1)),
}
# Which module group each port is on, and (optionally) the module that later covered it.
PORT_HOST = {'Harmony forward': 'PMA-2', 'Harmony zenith': 'PMA-3', 'Harmony nadir': 'Harmony',
             'Unity nadir': 'Unity', 'Zvezda aft': 'Zvezda', 'Poisk zenith': 'Poisk', 'Rassvet nadir': 'Rassvet',
             'Prichal nadir': 'Prichal', 'Unity forward': 'PMA-2@Unity', 'Destiny forward': 'PMA-2@Destiny',
             'Zarya nadir': 'Zarya', 'Pirs nadir': 'Pirs', 'Nauka nadir': 'Nauka'}
PORT_COVERED_BY = {'Zarya nadir': ('Rassvet', 'Rassvet nadir'), 'Nauka nadir': ('Prichal', 'Prichal nadir')}
# Prichal's other four ports have never been used; they're marked but get no vehicle slot.
SPARE_PORTS = {
    'Prichal forward': ((-20.45, 0, -15.9), (1, 0, 0)),
    'Prichal aft': ((-23.75, 0, -15.9), (-1, 0, 0)),
}
PRICHAL_SIDE_HATCH = (-22.1, -1.2, -15.9)  # port-side hatch, facing the viewer (starboard is hidden)
# LL2 port names -> ours. Zvezda nadir and zenith are the Progress vehicles that delivered Pirs and
# Poisk, which stayed at the new module's outer port; Zarya forward is STS-88, which brought Unity.
ALIASES = {'Node 2 forward': 'Harmony forward', 'Zarya forward': 'Unity forward',
           'Zvezda nadir': 'Pirs nadir', 'Zvezda zenith': 'Poisk zenith'}


def _t(s):
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)


# When each module group was part of the station: (group, arrived, left or None), UTC.
MODULE_TIMELINE = [
    ('Zarya', _t('1998-11-21T00:00'), None),
    ('Unity', _t('1998-12-07T02:07'), None),
    ('PMA-2@Unity', _t('1998-12-07T02:07'), _t('2001-02-10T15:50')),
    ('Zvezda', _t('2000-07-26T00:45'), None),
    ('Destiny', _t('2001-02-10T15:50'), None),
    ('PMA-2@Destiny', _t('2001-02-10T15:50'), _t('2007-11-14T12:00')),
    ('Pirs', _t('2001-09-17T01:05'), _t('2021-07-26T10:56')),
    ('Harmony', _t('2007-11-14T12:00'), None),
    ('PMA-2', _t('2007-11-14T12:00'), None),
    ('Kibo', _t('2008-06-03T00:00'), None),
    ('Poisk', _t('2009-11-12T15:41'), None),
    ('Tranquility', _t('2010-02-12T00:00'), None),
    ('Rassvet', _t('2010-05-18T12:20'), None),
    ('PMA-3', _t('2017-03-26T12:00'), None),
    ('Nauka', _t('2021-07-29T13:29'), None),
    ('Prichal', _t('2021-11-26T15:19'), None),
]
# How modules arrive and leave in the animation: (groups, 'in' or 'out', when, launch or end of the
# flight, direction they fly from or to, not before). A module delivered or removed by a Progress
# flies with it instead (found from the docking data). Internal moves (PMA-2) just switch.
MODULE_FLIGHTS = [
    # Zarya, the first module: launched Nov 20, 1998 at 06:40 UTC. It flies in from the aft (where
    # Zvezda later joins it) through its first day, so the video opens on an empty frame.
    (('Zarya',), 'in', _t('1998-11-21T00:00'), _t('1998-11-20T06:40'), (-1, 0, 0), None),
    (('Unity', 'PMA-2@Unity'), 'in', _t('1998-12-07T02:07'), _t('1998-12-04T08:35'), (1, 0, 0), None),
    (('Zvezda',), 'in', _t('2000-07-26T00:45'), _t('2000-07-12T04:56'), (-1, 0, 0), None),
    (('Destiny',), 'in', _t('2001-02-10T15:50'), _t('2001-02-07T23:13'), (1, 0, 0), None),
    (('Pirs',), 'in', _t('2001-09-17T01:05'), _t('2001-09-14T23:35'), (0, 0, -1), None),
    (('Harmony', 'PMA-2'), 'in', _t('2007-11-14T12:00'), _t('2007-11-12T00:00'), (1, 0, 0), None),
    (('Kibo',), 'in', _t('2008-06-03T00:00'), _t('2008-05-31T21:02'), (0, -1, 0), None),
    (('Poisk',), 'in', _t('2009-11-12T15:41'), _t('2009-11-10T14:22'), (0, 0, 1), None),
    (('Tranquility',), 'in', _t('2010-02-12T00:00'), _t('2010-02-08T09:14'), (0, -1, 0), None),
    (('Rassvet',), 'in', _t('2010-05-18T12:20'), _t('2010-05-14T18:20'), (0, 0, -1), None),
    (('PMA-3',), 'in', _t('2017-03-26T12:00'), _t('2017-03-25T12:00'), (0, 0, 1), None),
    (('Pirs',), 'out', _t('2021-07-26T10:56'), _t('2021-07-26T12:39'), (0, 0, -1), None),
    # Nauka launched Jul 21 but can't appear until Pirs (which left from the same spot) is gone.
    (('Nauka',), 'in', _t('2021-07-29T13:29'), _t('2021-07-21T14:58'), (0, 0, -1), _t('2021-07-27T06:00')),
    (('Prichal',), 'in', _t('2021-11-26T15:19'), _t('2021-11-24T13:06'), (0, 0, -1), None),
]


def modules_present(when=None):
    """Module groups that are part of the station at `when` (default: today's configuration)."""
    if when is None:
        return {g for g, _, left in MODULE_TIMELINE if left is None}
    return {g for g, arrived, left in MODULE_TIMELINE if arrived <= when and (left is None or when < left)}


def port_open(port, groups):
    """Whether a port exists in this configuration: its module is there and nothing covers it."""
    covered = PORT_COVERED_BY.get(port)
    return PORT_HOST[port] in groups and not (covered and covered[0] in groups)


def resolve_port(name, docked=None):
    """Our name for an LL2 port, given when the vehicle docked there."""
    name = ALIASES.get(name, name)
    covered = PORT_COVERED_BY.get(name)
    if covered and docked:
        arrived = next(a for g, a, _ in MODULE_TIMELINE if g == covered[0])
        if docked >= arrived - timedelta(hours=1):
            return covered[1]
    return name


SLOT_LENGTH, SLOT_WIDTH = 7.6, 3.4
# Font sizes (output px).
TITLE_PT, LEGEND_PT, LABEL_PT, DETAIL_PT, MODULE_PT, DIRECTION_PT = 38, 21, 23, 20, 17, 20
# Vehicle solar arrays point partly out of the picture plane; drawing them at half length is
# closer to how they look and keeps side-by-side ports (Unity and Rassvet nadir) from colliding.
SIDE = 0.5
# Labels below Unity nadir start just left of the port, between Rassvet's and Harmony's vehicles.
LABEL_SHIFT = {'Unity nadir': -1.0}    # dashed envelope for an empty port

# --- Projection and drawing helpers -------------------------------------------

def mix(hex_color, other, amount):
    a = tuple(int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    b = tuple(int(other[i:i + 2], 16) for i in (1, 3, 5))
    return '#' + ''.join(f'{round(x + (y - x) * amount):02x}' for x, y in zip(a, b))


def find_font(bold=False):
    for path, index in (('/System/Library/Fonts/HelveticaNeue.ttc', 1 if bold else 0),
                        ('/System/Library/Fonts/Helvetica.ttc', 1 if bold else 0)):
        if os.path.exists(path):
            return lambda size: ImageFont.truetype(path, size * SS, index=index)
    import matplotlib
    path = os.path.join(matplotlib.get_data_path(), 'fonts', 'ttf',
                        'DejaVuSans-Bold.ttf' if bold else 'DejaVuSans.ttf')
    return lambda size: ImageFont.truetype(path, size * SS)


class Canvas:
    def __init__(self, bounds, theme, margin):
        (x0, z0), (x1, z1) = bounds
        self.theme = theme
        self.k = SCALE * SS
        left, top, right, bottom = margin
        self.ox = (left - x0 * SCALE) * SS
        self.oy = (top + z1 * SCALE) * SS
        w = int((x1 - x0) * SCALE + left + right)
        h = int((z1 - z0) * SCALE + top + bottom)
        self.img = Image.new('RGBA', (w * SS, h * SS), theme['surface'])
        self.draw = ImageDraw.Draw(self.img)
        self.regular, self.bold = find_font(), find_font(bold=True)
        self.placed = []  # bounding boxes of port labels drawn so far
        self.shift = (0, 0)  # pixel offset for a module in flight (see render_image)

    def project(self, p):
        x, y, z = p
        return (self.ox + self.shift[0] + (x + y * DEPTH * math.cos(ANGLE)) * self.k,
                self.oy + self.shift[1] - (z + y * DEPTH * math.sin(ANGLE)) * self.k)

    def direction(self, d):
        a, b = self.project(d), self.project((0, 0, 0))
        dx, dy = a[0] - b[0], a[1] - b[1]
        n = math.hypot(dx, dy)
        return dx / n, dy / n

    def frame(self, origin, d):
        """Map (u, v) meters (u outward along d, v across) to pixels around a screen origin."""
        dx, dy = d
        ox, oy = origin
        return lambda u, v: (ox + (u * dx - v * dy) * self.k, oy + (u * dy + v * dx) * self.k)

    def poly(self, to_px, pts, fill, outline=None, width=1):
        self.draw.polygon([to_px(u, v) for u, v in pts], fill=fill, outline=outline, width=width * SS)

    def text(self, xy, s, size, fill, bold=False, anchor='la', halo=True):
        font = (self.bold if bold else self.regular)(size)
        self.draw.text(xy, s, font=font, fill=fill, anchor=anchor,
                       stroke_width=(3 * SS if halo else 0), stroke_fill=self.theme['surface'])
        return self.draw.textbbox(xy, s, font=font, anchor=anchor)

    def finish(self):
        return self.img.resize((self.img.width // SS, self.img.height // SS), Image.LANCZOS)


def ellipse(cu, cv, ru, rv, n=40):
    return [(cu + ru * math.cos(t), cv + rv * math.sin(t)) for t in (2 * math.pi * i / n for i in range(n))]


def rounded_rect(u0, u1, half, r=0.35, n=6):
    r = min(r, (u1 - u0) / 2, half)
    pts = []
    for cu, cv, a0 in ((u1 - r, half - r, 0), (u0 + r, half - r, 90), (u0 + r, -half + r, 180),
                       (u1 - r, -half + r, 270)):
        pts += [(cu + r * math.cos(math.radians(a0 + 90 * i / n)), cv + r * math.sin(math.radians(a0 + 90 * i / n)))
                for i in range(n + 1)]
    return pts


def cylinder(c, p0, p1, diameter, fill, outline):
    a, b = c.project(p0), c.project(p1)
    length = math.dist(a, b) / c.k
    d = ((b[0] - a[0]) / (length * c.k), (b[1] - a[1]) / (length * c.k))
    to_px = c.frame(a, d)
    c.poly(to_px, rounded_rect(0, length, diameter / 2, r=0.3), fill, outline, 1)
    return to_px, length


def dashed(c, pts, color, dash=10, gap=7, width=2):
    pts = pts + pts[:1]
    on, left = True, dash * SS
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        seg = math.dist((x0, y0), (x1, y1))
        pos = 0.0
        while pos < seg:
            step = min(left, seg - pos)
            if on:
                t0, t1 = pos / seg, (pos + step) / seg
                c.draw.line([(x0 + (x1 - x0) * t0, y0 + (y1 - y0) * t0), (x0 + (x1 - x0) * t1, y0 + (y1 - y0) * t1)],
                            fill=color, width=width * SS)
            pos += step
            left -= step
            if left <= 0:
                on = not on
                left = (dash if on else gap) * SS

# --- Vehicles (drawn in u, v meters: u outward from the port, v across) -----------

def solar_panel(c, to_px, u0, u1, v0, v1, theme):
    c.poly(to_px, [(u0, v0), (u1, v0), (u1, v1), (u0, v1)], theme['array'], theme['array_line'], 1)
    for i in range(1, int(abs(v1 - v0) / 0.9)):
        v = v0 + (v1 - v0) * i / int(abs(v1 - v0) / 0.9)
        c.draw.line([to_px(u0, v), to_px(u1, v)], fill=theme['array_line'], width=SS)


def draw_dragon(c, to_px, body, theme, cargo=False):
    dark, light = mix(body, '#000000', 0.3), mix(body, '#ffffff', 0.85)
    c.poly(to_px, [(0, -0.6), (0.45, -0.6), (0.45, 0.6), (0, 0.6)], dark)
    capsule = [(0.45, -0.85), (3.3, -1.95), (3.6, -1.95), (3.6, 1.95), (3.3, 1.95), (0.45, 0.85)]
    c.poly(to_px, capsule, light, dark, 1)
    c.poly(to_px, [(1.0, -1.06), (3.3, -1.95), (3.6, -1.95), (3.6, 1.95), (3.3, 1.95), (1.0, 1.06)], light, dark, 1)
    c.poly(to_px, [(3.6, -1.85), (6.4, -1.85), (6.4, 1.85), (3.6, 1.85)], body, dark, 1)
    c.poly(to_px, [(3.6, 0), (6.4, 0), (6.4, 1.85), (3.6, 1.85)], theme['array'], dark, 1)  # trunk solar cells
    if not cargo:  # crew Dragon: windows
        for v in (-0.9, 0.9):
            c.poly(to_px, ellipse(2.4, v, 0.22, 0.22, 12), dark)


def draw_cygnus(c, to_px, body, theme, xl=False):
    dark, light = mix(body, '#000000', 0.3), mix(body, '#ffffff', 0.8)
    pcm = 5.9 if xl else 4.6
    c.poly(to_px, [(0, -1.0), (0.35, -1.0), (0.35, 1.0), (0, 1.0)], dark)
    c.poly(to_px, rounded_rect(0.35, 0.35 + pcm, 1.53, r=0.5), light, dark, 1)
    for i in range(1, 4):
        u = 0.35 + pcm * i / 4
        c.draw.line([to_px(u, -1.53), to_px(u, 1.53)], fill=mix(body, '#ffffff', 0.55), width=SS)
    sm0 = 0.35 + pcm
    c.poly(to_px, [(sm0, -1.35), (sm0 + 1.3, -1.35), (sm0 + 1.3, 1.35), (sm0, 1.35)], body, dark, 1)
    rv = 1.85 * SIDE
    for v in (-(1.6 + rv), 1.6 + rv):  # UltraFlex fan arrays, seen at an angle
        c.poly(to_px, ellipse(sm0 + 0.65, v, 1.85, rv, 36), theme['array'], theme['array_line'], 1)
        for i in range(10):
            t = math.pi * 2 * i / 10
            c.draw.line([to_px(sm0 + 0.65, v), to_px(sm0 + 0.65 + 1.85 * math.cos(t), v + rv * math.sin(t))],
                        fill=theme['array_line'], width=SS)


def draw_progress(c, to_px, body, theme, soyuz=False):
    dark, light = mix(body, '#000000', 0.3), mix(body, '#ffffff', 0.8)
    c.poly(to_px, [(0, -0.25), (0.45, -0.25), (0.45, 0.25), (0, 0.25)], dark)
    if soyuz:
        c.poly(to_px, ellipse(1.6, 0, 1.15, 1.13), light, dark, 1)                       # orbital module
        c.poly(to_px, [(2.6, -0.8), (2.6, 0.8), (4.6, 1.12), (4.75, 0.9), (4.75, -0.9), (4.6, -1.12)],
               mix(body, '#ffffff', 0.5), dark, 1)                                           # descent module
    else:
        c.poly(to_px, ellipse(1.9, 0, 1.45, 1.13), light, dark, 1)                       # cargo module
        c.poly(to_px, [(3.2, -0.85), (4.75, -0.85), (4.75, 0.85), (3.2, 0.85)],
               mix(body, '#ffffff', 0.5), dark, 1)                                           # refueling module
    c.poly(to_px, [(4.75, -1.1), (5.2, -1.36), (7.3, -1.36), (7.3, 1.36), (5.2, 1.36), (4.75, 1.1)],
           body, dark, 1)                                                                    # service module
    for sign in (1, -1):
        c.draw.line([to_px(5.9, 1.36 * sign), to_px(5.9, 1.9 * sign)], fill=dark, width=2 * SS)
        solar_panel(c, to_px, 5.35, 6.45, 1.9 * sign, (1.9 + 4.0 * SIDE) * sign, theme)


def draw_htvx(c, to_px, body, theme):
    dark, light = mix(body, '#000000', 0.3), mix(body, '#ffffff', 0.8)
    c.poly(to_px, [(0, -1.0), (0.35, -1.0), (0.35, 1.0), (0, 1.0)], dark)
    c.poly(to_px, rounded_rect(0.35, 4.0, 2.2, r=0.6), light, dark, 1)
    c.poly(to_px, [(4.0, -2.2), (7.2, -2.2), (7.2, 2.2), (4.0, 2.2)], body, dark, 1)
    for sign in (1, -1):
        solar_panel(c, to_px, 5.0, 6.6, 2.4 * sign, (2.4 + 5.0 * SIDE) * sign, theme)


def draw_starliner(c, to_px, body, theme):
    dark, light = mix(body, '#000000', 0.3), mix(body, '#ffffff', 0.8)
    c.poly(to_px, [(0, -0.6), (0.4, -0.6), (0.4, 0.6), (0, 0.6)], dark)
    c.poly(to_px, [(0.4, -1.2), (2.7, -2.28), (2.7, 2.28), (0.4, 1.2)], light, dark, 1)
    c.poly(to_px, [(2.7, -2.28), (5.0, -2.28), (5.0, 2.28), (2.7, 2.28)], body, dark, 1)
    c.poly(to_px, [(4.2, -2.28), (5.0, -2.28), (5.0, 2.28), (4.2, 2.28)], theme['array'], dark, 1)


def draw_dream_chaser(c, to_px, body, theme):
    dark, light = mix(body, '#000000', 0.3), mix(body, '#ffffff', 0.8)
    c.poly(to_px, [(0, -0.8), (0.4, -0.8), (0.4, 0.8), (0, 0.8)], dark)
    c.poly(to_px, rounded_rect(0.4, 4.4, 1.5, r=0.4), body, dark, 1)                    # Shooting Star
    for sign in (1, -1):
        solar_panel(c, to_px, 1.2, 3.6, 1.7 * sign, (1.7 + 2.5 * SIDE) * sign, theme)
    c.poly(to_px, [(4.4, -1.2), (6.0, -1.4), (10.5, -0.6), (11.2, 0), (10.5, 0.6), (6.0, 1.4), (4.4, 1.2)],
           light, dark, 1)
    c.poly(to_px, [(5.5, -1.3), (8.6, -3.4), (9.4, -3.1), (9.0, -0.9)], light, dark, 1)
    c.poly(to_px, [(5.5, 1.3), (8.6, 3.4), (9.4, 3.1), (9.0, 0.9)], light, dark, 1)


def draw_generic(c, to_px, body, theme):
    c.poly(to_px, rounded_rect(0, 7.0, 1.6, r=0.6), mix(body, '#ffffff', 0.6), mix(body, '#000000', 0.3), 1)


FAMILIES = [  # (family, substring in vehicle name/config, length m, draw)
    ('dragon', 'cargo dragon', 6.4, lambda c, t, b, th: draw_dragon(c, t, b, th, cargo=True)),
    ('dragon', 'dragon', 6.4, draw_dragon),
    ('cygnus', 'cygnus', 7.5, lambda c, t, b, th: draw_cygnus(c, t, b, th, xl=False)),
    ('progress', 'progress', 7.3, draw_progress),
    ('soyuz', 'soyuz', 7.3, lambda c, t, b, th: draw_progress(c, t, b, th, soyuz=True)),
    ('htv-x', 'htv', 7.2, draw_htvx),
    ('starliner', 'starliner', 5.0, draw_starliner),
    ('dream-chaser', 'dream chaser', 11.2, draw_dream_chaser),
]


# Mission types: (legend label, palette slot). Crewed vehicles all return, so three types cover every case.
# Slots are the validated categorical colors: blue, orange, aqua.
MISSIONS = {
    'crew': ('Crew · returns to Earth', 0),
    'cargo-return': ('Cargo · returns to Earth', 2),
    'cargo-burn': ('Cargo · burns up on reentry', 1),
}
MISSION_RULES = [  # (substring in vehicle name/config, mission), first match wins
    ('cargo dragon', 'cargo-return'), ('dragon 1', 'cargo-return'), ('space shuttle', 'crew'), ('dragon', 'crew'), ('soyuz', 'crew'), ('starliner', 'crew'),
    ('dream chaser', 'cargo-return'), ('progress', 'cargo-burn'), ('cygnus', 'cargo-burn'),
    ('htv', 'cargo-burn'), ('atv', 'cargo-burn'), ('tianzhou', 'cargo-burn'),
]


def mission_of(visit):
    text = f"{visit.get('vehicle', '')} {visit.get('vehicle_config', '')}".lower()
    for key, mission in MISSION_RULES:
        if key in text:
            return mission
    if 'crew' in (visit.get('vehicle_type') or '').lower():
        return 'crew'
    return None


def color_key(visit, color_by):
    """(sort order, palette slot or None, legend label) for a visit."""
    if color_by == 'agency':
        slot = agency_slot(visit.get('agency'))
        return (99 if slot is None else slot, slot, AGENCIES[slot][0] if slot is not None else 'Other agencies')
    mission = mission_of(visit)
    if mission is None:
        return 99, None, 'Unknown mission type'
    label, slot = MISSIONS[mission]
    return list(MISSIONS).index(mission), slot, label


def vehicle_family(name, config):
    text = f'{name} {config}'.lower()
    for family, key, length, fn in FAMILIES:
        if key in text:
            if family == 'cygnus' and ' xl' in f' {text}':
                return family, 8.8, lambda c, t, b, th: draw_cygnus(c, t, b, th, xl=True)
            return family, length, fn
    return 'generic', 7.0, draw_generic


# Vehicles that look different from the rest of their family get their own image name. Until that
# image exists, the family's image (or drawing) stands in. Keyed by LL2 vehicle_config.
VARIANTS = {  # config -> (image name, length m, fallback image name)
    'Dragon 1': ('dragon-1', 6.1, 'dragon'),
    'H-II Transfer Vehicle (HTV)': ('htv', 9.8, 'htv-x'),
    'Space Shuttle': ('space-shuttle', 14.1, None),  # belly to tail top; sized so the orbiter is 37 m long
    'Automated Transfer Vehicle (ATV)': ('atv', 10.3, None),
}


VEHICLE_IMAGES = Path('vehicle_images')


def vehicle_images_dir():
    """The folder of custom vehicle artwork, if there is one: ./vehicle_images."""
    return VEHICLE_IMAGES if VEHICLE_IMAGES.is_dir() else None


def vehicle_image(vehicle_images, visit):
    """The custom PNG for this vehicle and the length to draw it at, or (None, drawing's length)."""
    family, length, _ = vehicle_family(visit['vehicle'], visit.get('vehicle_config', ''))
    names = [family]
    if variant := VARIANTS.get(visit.get('vehicle_config')):
        name, variant_length, fallback = variant
        names = [name] + ([fallback] if fallback else [])
        length = variant_length if fallback else length
    for name in names if vehicle_images else []:
        if (path := vehicle_images / f'{name}.png').exists():
            return path, (variant[1] if variant else length)
    return None, length


# Images whose docking point isn't the middle of the left edge: (x, y) of the docking point as
# fractions of the image, the side the vehicle docks with ('left' or 'top'), and whether to mirror
# it end to end. The Space Shuttle docked with the port in its payload bay, so it sits across the
# port; mirrored, its nose points zenith when it's docked at a forward port.
IMAGE_DOCK = {'space-shuttle': ((0.327, 0.420), 'top', True)}


def paste_custom(c, path, origin, d, length):
    """Paste a user PNG scaled so its depth along the docking axis is `length`, with its docking
    point (the middle of its left edge unless IMAGE_DOCK says otherwise) at origin, facing along d."""
    art = Image.open(path).convert('RGBA')
    (fx, fy), side, mirror = IMAGE_DOCK.get(path.stem, ((0.0, 0.5), 'left', False))
    if side == 'top':  # turn it so the docking side is on the left: (x, y) -> (y, 1 - x)
        art = art.rotate(90, expand=True)
        fx, fy = fy, 1 - fx
    if mirror:
        art = art.transpose(Image.FLIP_TOP_BOTTOM)
        fy = 1 - fy
    w = max(1, int(length * c.k))
    art = art.resize((w, max(1, int(art.height * w / art.width))), Image.LANCZOS)
    angle = -math.degrees(math.atan2(d[1], d[0]))
    rotated = art.rotate(angle, expand=True, resample=Image.BICUBIC)
    # The art's +x runs along d and its +y along n = (-d_y, d_x); put its docking point on origin.
    along, across = art.width * (0.5 - fx), art.height * (0.5 - fy)
    cx = origin[0] + d[0] * along - d[1] * across
    cy = origin[1] + d[1] * along + d[0] * across
    c.img.alpha_composite(rotated, (int(cx - rotated.width / 2), int(cy - rotated.height / 2)))

# --- Flags (drawn in code; height h in canvas pixels) ---------------------------------

COUNTRY_RULES = [  # (substring of the LL2 agency name, country), first match wins
    ('spacex', 'US'), ('nasa', 'US'), ('national aeronautics', 'US'), ('boeing', 'US'), ('northrop', 'US'),
    ('sierra', 'US'), ('roscosmos', 'RU'), ('russian', 'RU'), ('japan', 'JP'), ('jaxa', 'JP'),
    ('european', 'EU'), ('china', 'CN'), ('cnsa', 'CN'), ('casc', 'CN'),
]
FLAG_RATIO = {'US': 1.9, 'RU': 1.5, 'JP': 1.5, 'EU': 1.5, 'CN': 1.5}


def country_of(agency):
    low = (agency or '').lower()
    return next((country for key, country in COUNTRY_RULES if key in low), None)


def star(cx, cy, r, rotation=-90):
    pts = []
    for i in range(10):
        rr = r if i % 2 == 0 else r * 0.38
        a = math.radians(rotation + 36 * i)
        pts.append((cx + rr * math.cos(a), cy + rr * math.sin(a)))
    return pts


def draw_flag(c, country, x, y, h):
    """Draw a small flag with its top-left corner at (x, y). Returns its width."""
    d = c.draw
    w = h * FLAG_RATIO[country]
    if country == 'US':
        for i in range(13):
            d.rectangle([x, y + h * i / 13, x + w, y + h * (i + 1) / 13], fill='#b22234' if i % 2 == 0 else '#ffffff')
        cw, ch = w * 0.4, h * 7 / 13
        d.rectangle([x, y, x + cw, y + ch], fill='#3c3b6e')
        r = max(SS * 0.45, h / 40)
        for row in range(5):
            for col in range(6 - row % 2):
                sx = x + cw * (col + 0.5 + 0.5 * (row % 2)) / 6
                sy = y + ch * (row + 0.5) / 5
                d.ellipse([sx - r, sy - r, sx + r, sy + r], fill='#ffffff')
    elif country == 'RU':
        for i, color in enumerate(('#ffffff', '#0039a6', '#d52b1e')):
            d.rectangle([x, y + h * i / 3, x + w, y + h * (i + 1) / 3], fill=color)
    elif country == 'JP':
        d.rectangle([x, y, x + w, y + h], fill='#ffffff')
        r = h * 0.3
        d.ellipse([x + w / 2 - r, y + h / 2 - r, x + w / 2 + r, y + h / 2 + r], fill='#bc002d')
    elif country == 'EU':
        d.rectangle([x, y, x + w, y + h], fill='#003399')
        for i in range(12):
            a = 2 * math.pi * i / 12
            d.polygon(star(x + w / 2 + h * 0.33 * math.cos(a), y + h / 2 + h * 0.33 * math.sin(a), h * 0.07),
                      fill='#ffcc00')
    elif country == 'CN':
        d.rectangle([x, y, x + w, y + h], fill='#ee1c25')
        d.polygon(star(x + w * 0.167, y + h * 0.25, h * 0.15), fill='#ffff00')
        for fx, fy in ((0.333, 0.1), (0.4, 0.2), (0.4, 0.35), (0.333, 0.45)):
            d.polygon(star(x + w * fx, y + h * fy, h * 0.05), fill='#ffff00')
    d.rectangle([x, y, x + w, y + h], outline='#6b6b6b', width=SS)  # keeps white fields visible
    return w

# --- Rendering ----------------------------------------------------------------------

def bounds():
    xs, zs = [], []

    def add(p):
        x, y, z = p
        xs.append(x + y * DEPTH * math.cos(ANGLE))
        zs.append(z + y * DEPTH * math.sin(ANGLE))

    for _, a, b, _, _ in MODULES:
        add(a), add(b)
    for name, (p, d) in PORTS.items():
        add(p), add(tuple(pi + di * SLOT_LENGTH for pi, di in zip(p, d)))
    return (min(xs), min(zs)), (max(xs), max(zs))


DIM = 0.7  # how far a legend entry for a type not on screen fades toward the background


def mix(color, toward, f):
    """`color` moved fraction f of the way to `toward` (both '#rrggbb')."""
    a = [int(color[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(toward[i:i + 2], 16) for i in (1, 3, 5)]
    return '#' + ''.join(f'{round(x + (y - x) * f):02x}' for x, y in zip(a, b))


def theme_for(name):
    t = dict(THEMES['light' if name == 'light' else 'dark'])
    if name == 'black':
        t.update(surface='#000000', ink='#f2f2f2', ink2='#a8a8a8', other='#6e6e6e',
                 module='#2b3038', module_line='#7a8494', context='#15181c', context_line='#2a2f36',
                 array='#22304d', array_line='#4d6090', port='#c3cad6', slot='#6c7586')
    elif name == 'light':
        t.update(module='#e3e7ed', module_line='#8b95a5', context='#f1f3f6', context_line='#d5dae1',
                 array='#2b3a5c', array_line='#5d6f95',
                 port='#4a5468', slot='#9aa4b5')
    else:
        t.update(module='#3a3f48', module_line='#7b8494', context='#24272c', context_line='#353a42',
                 array='#22304d', array_line='#4d6090',
                 port='#b9c1cf', slot='#6c7586')
    return t


def render(occupancy, out, title, theme_name='light', vehicle_images=None, template=False,
           color_by='mission', legend=None, when=None):
    render_image(occupancy, title, theme_name, vehicle_images, template, color_by, legend, when=when).save(out)


def render_image(occupancy, title, theme_name='light', vehicle_images=None, template=False,
                 color_by='mission', legend=None, moving=None, when=None, flying=None):
    """Draw the station and return an RGB image. `legend` overrides the legend entries (a list of
    visits whose colors to show), so an animation can keep one legend across every frame.
    `moving` lists vehicles arriving or leaving (drawn unlabeled): dicts with port, visit,
    mode ('in' or 'out') and out (0 = docked, 1 = just outside the image); or mode 'move' with
    from_port and progress (0 to 1) for a vehicle relocating from from_port to port.
    `when` picks the station configuration (default: today's). `flying` lists module groups arriving
    or leaving: dicts with groups, mode, out (as above), direction, and carrier (a `moving` entry
    for the Progress that brought or took the module, which it then flies with) or None."""
    t = theme_for(theme_name)
    (x0, z0), (x1, z1) = bounds()
    margin = (400, 230, 400, 130)   # left, top, right, bottom (px): room for labels, title, legend
    c = Canvas(((x0, z0), (x1, z1)), t, margin)
    moving = moving or []

    # Which module groups are drawn, and where: docked ones in place, flying ones offset.
    present = modules_present(when)
    offsets = {g: (0, 0) for g in present}
    for f in flying or []:
        shift = module_shift(c, f, vehicle_images)
        offsets.update({g: shift for g in f['groups']})

    # Background: labs that carry no visiting-vehicle ports, for context.
    for name, p0, p1, dia, group in CONTEXT_MODULES:
        if group in offsets:
            c.shift = offsets[group]
            cylinder(c, p0, p1, dia, t['context'], t['context_line'])
            c.shift = (0, 0)

    # Station modules.
    for name, p0, p1, dia, group in MODULES:
        if group not in offsets:
            continue
        c.shift = offsets[group]
        to_px, length = cylinder(c, p0, p1, dia, t['module'], t['module_line'])
        for i in range(1, int(length // 2.2)):
            u = length * i / int(length // 2.2)
            c.draw.line([to_px(u, -dia / 2), to_px(u, dia / 2)], fill=mix(t['module'], t['module_line'], 0.35),
                        width=SS)
        c.shift = (0, 0)
    for name, center, r, group in SPHERES:
        if group not in offsets:
            continue
        c.shift = offsets[group]
        cx, cy = c.project(center)
        c.draw.ellipse([cx - r * c.k, cy - r * c.k, cx + r * c.k, cy + r * c.k], fill=t['module'],
                       outline=t['module_line'], width=SS)
        c.shift = (0, 0)
    label_modules(c, t, offsets)

    # Spare Prichal ports: small collars only.
    if 'Prichal' in offsets:
        c.shift = offsets['Prichal']
        for name, (p, d) in SPARE_PORTS.items():
            draw_collar(c, p, d, t)
        hx, hy = c.project(PRICHAL_SIDE_HATCH)
        r = 0.55 * c.k
        c.draw.ellipse([hx - r, hy - r * 0.8, hx + r, hy + r * 0.8], outline=t['port'], width=3 * SS)
        c.shift = (0, 0)

    # Vehicles in motion (animation only): drawn first so docked vehicles and labels sit on top.
    for m in moving:
        p, d = PORTS[m['port']]
        origin, dv = c.project(p), c.direction(d)
        length = vehicle_image(vehicle_images, m['visit'])[1]
        if m['mode'] == 'move':
            sp, sd = PORTS[m['from_port']]
            at, dv = relocation_pose(c, c.project(sp), c.direction(sd), origin, dv, length, m['progress'],
                                     station_box(c, present))
        else:
            shift = m['out'] * (exit_distance(c, origin, dv) + (length + 2) * c.k)
            at = (origin[0] + dv[0] * shift, origin[1] + dv[1] * shift)
        draw_vehicle(c, m['visit'], at, dv, t, vehicle_images, color_by)

    # Ports: a labeled vehicle where docked, an unlabeled dashed slot where empty.
    for name, (p, d) in PORTS.items():
        if not port_open(name, present):
            continue
        draw_collar(c, p, d, t)
        origin, dv = c.project(p), c.direction(d)
        visit = occupancy.get(name)
        if visit:
            length = draw_vehicle(c, visit, origin, dv, t, vehicle_images, color_by)
            slot = color_key(visit, color_by)[1]
            label_port(c, origin, dv, length, label_name(visit), [vehicle_subtitle(visit), visit['detail']], t,
                       shift=LABEL_SHIFT.get(name), flag=country_of(visit.get('agency')),
                       swatch=t['series'][slot] if slot is not None else t['other'])
            continue
        # While a vehicle is arriving at or leaving this port, show nothing: the outline appears
        # only once the last vehicle is completely gone.
        if any(name in (m['port'], m.get('from_port')) for m in moving):
            continue
        if not template:  # only the blank template outlines and names empty ports
            continue
        to_px = c.frame(origin, dv)
        dashed(c, [to_px(u, v) for u, v in rounded_rect(0.3, SLOT_LENGTH, SLOT_WIDTH / 2, r=0.6)], t['slot'])
        label_port(c, origin, dv, SLOT_LENGTH, name, 'available', t, muted=True, shift=LABEL_SHIFT.get(name))

    # Title and legend.
    c.text((40 * SS, 36 * SS), title, TITLE_PT, t['ink'], bold=True, halo=False)
    if not template:
        x, cy = 40 * SS, (66 + TITLE_PT) * SS
        shown = legend if legend is not None else occupancy.values()
        # The animation's legend lists every type in the video; types not on screen right now
        # (docked or moving) are dimmed.
        here = {color_key(v, color_by) for v in list(occupancy.values()) + [m['visit'] for m in moving or ()]}
        for key in sorted({color_key(v, color_by) for v in shown}, key=lambda k: k[0]):
            _, slot, name = key
            color = t['series'][slot] if slot is not None else t['other']
            ink = t['ink2']
            if key not in here:
                color, ink = mix(color, t['surface'], DIM), mix(ink, t['surface'], DIM)
            half = LEGEND_PT * SS // 2
            c.draw.rounded_rectangle([x, cy - half, x + 2 * half, cy + half], radius=4 * SS, fill=color)
            box = c.text((x + 2 * half + 10 * SS, cy), name,
                         LEGEND_PT, ink, anchor='lm', halo=False)
            x = box[2] + 30 * SS
    direction_labels(c, t)
    return c.finish().convert('RGB')


def tracked_tile(c, text, size, color, tracking=0.35):
    """Text with extra letter spacing on a transparent tile, so it can be rotated."""
    font = c.regular(size)
    widths = [c.draw.textlength(ch, font=font) for ch in text]
    space = size * SS * tracking
    w = int(sum(widths) + space * (len(text) - 1)) + 4 * SS
    h = int(size * SS * 1.4)
    tile = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    td, x = ImageDraw.Draw(tile), 2 * SS
    for ch, cw in zip(text, widths):
        td.text((x, h / 2), ch, font=font, fill=color, anchor='lm')
        x += cw + space
    return tile


def direction_labels(c, t):
    """ZENITH and NADIR centered on the top and bottom edges; AFT and FORWARD on the left and
    right edges, level with the station's main axis."""
    W, H = c.img.size
    axis_y = c.project((0, 0, 0))[1]
    inset = 14 * SS
    for text, angle, pos in (('ZENITH', 0, ('mid', 'top')), ('NADIR', 0, ('mid', 'bottom')),
                             ('AFT', 90, ('left', axis_y)), ('FORWARD', -90, ('right', axis_y))):
        tile = tracked_tile(c, text, DIRECTION_PT, t['ink2']).rotate(angle, expand=True)
        hx, vy = pos
        x = {'mid': (W - tile.width) / 2, 'left': inset, 'right': W - inset - tile.width}[hx]
        y = {'top': inset, 'bottom': H - inset - tile.height}.get(vy, vy - tile.height / 2 if not isinstance(vy, str) else 0)
        c.img.alpha_composite(tile, (int(x), int(y)))


def draw_vehicle(c, visit, origin, dv, t, vehicle_images, color_by):
    """Draw a vehicle with its docking end at `origin`, pointing along dv. Returns its length (m)."""
    family, _, fn = vehicle_family(visit['vehicle'], visit.get('vehicle_config', ''))
    slot = color_key(visit, color_by)[1]
    body = t['series'][slot] if slot is not None else t['other']
    custom, length = vehicle_image(vehicle_images, visit)
    if custom:
        paste_custom(c, custom, origin, dv, length)
    else:
        fn(c, c.frame(origin, dv), body, t)
    return length


def station_box(c, groups):
    """Pixel box around the station as configured, including room for a vehicle at every open port."""
    pts = [c.project(q) for _, p0, p1, dia, g in MODULES if g in groups for q in (p0, p1)]
    for name, (p, d) in PORTS.items():
        if port_open(name, groups):
            pts.append(c.project(tuple(pi + di * (SLOT_LENGTH + 1) for pi, di in zip(p, d))))
    xs, ys = [q[0] for q in pts], [q[1] for q in pts]
    return min(xs), min(ys), max(xs), max(ys)


def relocation_pose(c, a, da, b, db, length, p, box):
    """Where a vehicle moving from port a (facing da) to port b (facing db) is, and which way it
    faces, at progress p (0 to 1). It backs straight out until clear of the station (`box`, from
    station_box), travels around the outside with rounded corners, and moves straight in. Speed
    eases in and out over the whole trip; the vehicle turns while it travels around."""
    margin = 2 * c.k
    x0, y0, x1, y1 = box[0] - margin, box[1] - margin, box[2] + margin, box[3] + margin

    def clear_of_box(q, d):  # step from q along d until outside the box (axis-aligned directions)
        if abs(d[0]) >= abs(d[1]):
            return ((x1 if d[0] > 0 else x0), q[1])
        return (q[0], (y1 if d[1] > 0 else y0))

    a_out, b_out = clear_of_box(a, da), clear_of_box(b, db)
    dot = da[0] * db[0] + da[1] * db[1]
    if dot > 0.5:        # same side: straight across
        route = [a, a_out, b_out, b]
    elif dot > -0.5:     # adjacent sides: one corner, outside the box
        corner = (b_out[0], a_out[1]) if abs(da[0]) < abs(da[1]) else (a_out[0], b_out[1])
        route = [a, a_out, corner, b_out, b]
    else:                # opposite sides: around whichever end is nearer
        if abs(da[0]) < abs(da[1]):   # top/bottom: go around the left or right end
            end = x0 if (a[0] - x0) + (b[0] - x0) < (x1 - a[0]) + (x1 - b[0]) else x1
            route = [a, a_out, (end, a_out[1]), (end, b_out[1]), b_out, b]
        else:
            end = y0 if (a[1] - y0) + (b[1] - y0) < (y1 - a[1]) + (y1 - b[1]) else y1
            route = [a, a_out, (a_out[0], end), (b_out[0], end), b_out, b]
    # Round the corners (Chaikin): the ends stay put, and the back-out and approach stay straight
    # until they near their corner.
    for _ in range(4):
        pts = [route[0]]
        for u, v in zip(route, route[1:]):
            pts += [(0.75 * u[0] + 0.25 * v[0], 0.75 * u[1] + 0.25 * v[1]),
                    (0.25 * u[0] + 0.75 * v[0], 0.25 * u[1] + 0.75 * v[1])]
        route = pts + [route[-1]]
    # Walk the route by distance, easing in and out.
    seg = [math.dist(u, v) for u, v in zip(route, route[1:])]
    total = sum(seg) or 1
    target = p * p * (3 - 2 * p) * total
    pos, walked = route[-1], 0
    for (u, v), dl in zip(zip(route, route[1:]), seg):
        if dl and walked + dl >= target:
            f = (target - walked) / dl
            pos = (u[0] + (v[0] - u[0]) * f, u[1] + (v[1] - u[1]) * f)
            break
        walked += dl
    # Face da while backing out, db while moving in, and turn in between (the shorter way).
    out_end, in_start = math.dist(a, a_out) * 0.6, total - math.dist(b, b_out) * 0.6
    turn_x = min(1, max(0, (target - out_end) / max(1, in_start - out_end)))
    turn_x = turn_x * turn_x * (3 - 2 * turn_x)
    ang_a, ang_b = math.atan2(da[1], da[0]), math.atan2(db[1], db[0])
    turn = (ang_b - ang_a + math.pi) % (2 * math.pi) - math.pi
    ang = ang_a + turn * turn_x
    return pos, (math.cos(ang), math.sin(ang))


def module_shift(c, f, vehicle_images):
    """Pixel offset of a module group in flight. A module carried by a Progress moves exactly as
    the Progress does; otherwise it slides along its direction until it's clear of the image."""
    if carrier := f.get('carrier'):
        p, d = PORTS[carrier['port']]
        origin, dv = c.project(p), c.direction(d)
        length = vehicle_image(vehicle_images, carrier['visit'])[1]
        shift = carrier['out'] * (exit_distance(c, origin, dv) + (length + 2) * c.k)
        return dv[0] * shift, dv[1] * shift
    dv = c.direction(f['direction'])
    points = [pt for _, a, b, _, g in MODULES + CONTEXT_MODULES if g in f['groups'] for pt in (a, b)]
    points += [ctr for _, ctr, _, g in SPHERES if g in f['groups']]
    inner = min((c.project(pt) for pt in points), key=lambda q: q[0] * dv[0] + q[1] * dv[1])
    shift = f['out'] * (exit_distance(c, inner, dv) + 5 * c.k)
    return dv[0] * shift, dv[1] * shift


def exit_distance(c, origin, dv):
    """Pixels from origin, along dv, to the edge of the image."""
    w, h = c.img.size
    ts = []
    for o, d, size in ((origin[0], dv[0], w), (origin[1], dv[1], h)):
        if d > 1e-9:
            ts.append((size - o) / d)
        elif d < -1e-9:
            ts.append(-o / d)
    return min(ts)


def draw_collar(c, p, d, t):
    origin, dv = c.project(p), c.direction(d)
    to_px = c.frame(origin, dv)
    c.poly(to_px, [(-0.05, -0.75), (0.3, -0.75), (0.3, 0.75), (-0.05, 0.75)], t['port'])


# Owner of each labeled module. Zarya was built in Russia but paid for and owned by NASA;
# Harmony and Tranquility were built in Italy for NASA.
MODULE_COUNTRY = {'Pirs': 'RU', 'Tranquility': 'US', 'Zvezda': 'RU', 'Zarya': 'US', 'Unity': 'US', 'Destiny': 'US', 'Harmony': 'US',
                  'Nauka': 'RU', 'Poisk': 'RU', 'Rassvet': 'RU', 'Prichal': 'RU', 'Kibo': 'JP'}


def flag_tile(country, h):
    """A greyscale flag on its own transparent tile, `h` canvas pixels tall."""
    w = int(math.ceil(h * FLAG_RATIO[country]))
    tile = Image.new('RGBA', (w + SS, int(h) + SS), (0, 0, 0, 0))
    draw_flag(SimpleNamespace(draw=ImageDraw.Draw(tile)), country, 0, 0, h)
    grey = tile.convert('LA').convert('RGBA')
    grey.putalpha(tile.getchannel('A'))
    return grey


def label_modules(c, t, offsets):
    """Module names in grey, each followed by a greyscale flag of the module's owner. `offsets` maps
    each module group on screen to its pixel offset (non-zero while it's flying in or out)."""
    spots = {'Pirs': ((-22.1, 0, -3.65), 'mm'), 'Zvezda': ((-30, 0, 0), 'mm'), 'Zarya': ((-15.8, 0, 0), 'mm'), 'Unity': ((-3.55, 0, 0), 'mm'),
             'Destiny': ((3.45, 0, 0), 'mm'), 'Harmony': ((11.3, 0, 0), 'mm'), 'Nauka': ((-22.1, 0, -7.7), 'mm'),
             'Poisk': ((-22.1, 0, 3.25), 'mm'), 'Rassvet': ((-9.4, 0, -4.45), 'mm'),
             'Prichal': ((-24.3, 0, -15.9), 'rm'), 'Kibo': ((11.3, -11.5, 0), 'mm')}
    font = c.regular(MODULE_PT)
    gap = 6 * SS
    for name, (p, anchor) in spots.items():
        if name not in offsets:
            continue
        c.shift = offsets[name]
        x, y = c.project(p)
        c.shift = (0, 0)
        flag = flag_tile(MODULE_COUNTRY[name], round(MODULE_PT * 0.7) * SS)
        if name in ('Nauka', 'Rassvet', 'Poisk', 'Pirs'):
            # Name runs along the module (reading upward); the flag sits upright at its end, above it.
            box = c.draw.textbbox((0, 0), name, font=font)
            tile = Image.new('RGBA', (box[2] + 4 * SS, box[3] + 4 * SS), (0, 0, 0, 0))
            ImageDraw.Draw(tile).text((2 * SS, 2 * SS), name, font=font, fill=t['ink2'])
            tile = tile.rotate(90, expand=True)
            top = y - (tile.height + gap + flag.height) / 2
            c.img.alpha_composite(flag, (int(x - flag.width / 2), int(top)))
            c.img.alpha_composite(tile, (int(x - tile.width / 2), int(top + flag.height + gap)))
        else:
            width = c.draw.textlength(name, font=font)
            # Left edge of the name, so that name + gap + flag is centered (or ends at the anchor).
            left = x - (width + gap + flag.width) / 2 if anchor[0] == 'm' else x - (width + gap + flag.width)
            box = c.text((left, y), name, MODULE_PT, t['ink2'], anchor='lm', halo=False)
            c.img.alpha_composite(flag, (int(box[2] + gap), int((box[1] + box[3]) / 2 - flag.height / 2)))


TYPE_NAMES = {  # LL2 vehicle_config -> how the label names the type
    'H-II Transfer Vehicle (HTV)': 'HTV', 'Automated Transfer Vehicle (ATV)': 'ATV',
    'CST-100 Starliner': 'Starliner', 'Progress-M (modified)': 'Progress-M (mod.)',
}


def label_name(visit):
    """First line of a vehicle's label. Shuttles go by orbiter name: 'Discovery'."""
    name = short_name(visit['vehicle'])
    return name.removeprefix('Space Shuttle ') if visit.get('vehicle_config') == 'Space Shuttle' else name


def vehicle_subtitle(visit):
    """Type, then mission and other names LL2 has that the first line doesn't already say:
    'Crew Dragon 2 · Crew-13 · C213', and just '95P' under 'Progress MS-29'. Can be empty. Shuttles get just the mission
    ('STS-133'): the picture shows the type, and the orbiter is already named."""
    name = label_name(visit)
    config = visit.get('vehicle_config') or ''
    shuttle = config == 'Space Shuttle'
    # Words, plus each one without its digits, so 'Soyuz TMA-M' counts as said by 'Soyuz TMA-08M'.
    words = lambda text: {v for w in re.findall(r'[a-z0-9]+', text.lower()) for v in (w, re.sub(r'\d', '', w)) if v}
    # Every word already in the first line or an earlier part ('Soyuz MS' under 'Soyuz MS-13'):
    # nothing new, so leave it out.
    seen = lambda text: words(text) <= words(' '.join([name] + parts))
    parts = []
    if config and not shuttle and not seen(TYPE_NAMES.get(config, config)):
        parts.append(TYPE_NAMES.get(config, config))

    def add(text):
        text = (text or '').strip()
        if text and not seen(text):
            parts.append(text)

    # The mission: what follows the rocket in LL2's launch name, e.g. 'Falcon 9 Block 5 | Crew-13'.
    mission = (visit.get('launch') or '').split(' | ')[-1]
    main, _, extra = mission.partition(' (')
    if main and main.split()[-1].lower() not in name.lower():   # 'Soyuz MS-29' repeats the name
        add(main)
    add(extra.rstrip(')'))
    # A short serial is a name too: orbiter OV-103, capsule C213. Long factory codes are skipped.
    if not shuttle and re.fullmatch(r'[A-Z]{1,3}-?\d{1,4}', visit.get('serial_number') or ''):
        add(visit['serial_number'])
    # Cygnus dedications, e.g. 'Cygnus CRS NG-25 (S.S. James "Jim" A. Lovell)'.
    if m := re.search(r'\((S\.S\. [^)]*)\)', visit['vehicle'] or ''):
        add(m.group(1))
    return ' · '.join(parts)


def label_port(c, origin, d, length, line1, line2, t, muted=False, shift=None, flag=None, swatch=None):
    """Two-line label just beyond the vehicle or slot, on the side it points to. `shift` (meters)
    left-aligns a label above or below a vertical port at that offset instead of centering it.
    `flag` is a country code drawn after the first line; `swatch` a color for a small square
    before it (the vehicle's mission color, matching the legend). `line2` may be a list of lines."""
    details = [line2] if isinstance(line2, str) else [d2 for d2 in line2 if d2]
    lh = (DETAIL_PT + 7) * SS   # detail line spacing
    extra = (len(details) - 1) * lh
    gap = 0.6
    x, y = origin[0] + d[0] * (length + gap) * c.k, origin[1] + d[1] * (length + gap) * c.k
    if abs(d[0]) > abs(d[1]):   # horizontal: beside the end
        anchor1, anchor2 = ('ls', 'lt') if d[0] > 0 else ('rs', 'rt')
        y1, y2 = y - 2 * SS, y + 8 * SS
    elif d[1] < 0:              # pointing up: above
        anchor1, anchor2 = 'ms', 'ms'
        y1, y2 = y - (DETAIL_PT + 8) * SS - extra, y - 2 * SS - extra
    else:                       # pointing down: below
        anchor1, anchor2 = 'mt', 'mt'
        y1, y2 = y + 2 * SS, y + (LABEL_PT + 8) * SS
    if shift is not None and anchor1[0] == 'm':
        x += shift * c.k
        anchor1, anchor2 = 'l' + anchor1[1], 'l' + anchor2[1]
    # Make room for the flag after the first line: the text block moves away from its anchor.
    flag_h = round(LABEL_PT * 0.72) * SS
    flag_gap = 8 * SS
    flag_w = flag_h * FLAG_RATIO[flag] if flag else 0
    # Room for the swatch before the first line and the flag after it; the text moves accordingly.
    pre = flag_h + flag_gap if swatch else 0
    post = flag_w + flag_gap if flag else 0
    x1 = {'l': x + pre, 'r': x - post, 'm': x + (pre - post) / 2}[anchor1[0]]
    # Slide away from the vehicle (down for horizontal ports) until clear of earlier labels.
    step = (-6 if d[1] < 0 and abs(d[1]) >= abs(d[0]) else 6) * SS
    font1, font2 = (c.regular if muted else c.bold)(LABEL_PT), c.regular(DETAIL_PT)
    pad = 6 * SS

    def details_box(top):
        boxes = [c.draw.textbbox((x, top + k * lh), text, font=font2, anchor=anchor2) for k, text in enumerate(details)]
        return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))

    # Keep the label inside the image: a long vehicle (the Space Shuttle) can push it off the edge.
    b1 = c.draw.textbbox((x1, y1), line1, font=font1, anchor=anchor1)
    b2 = details_box(y2)
    left, right = min(b1[0] - pre, b2[0]), max(b1[2] + post, b2[2])
    edge = 70 * SS  # clear of the FORWARD and AFT labels
    if left < edge or right > c.img.width - edge:
        # Pin the block to the edge, aligned to it, so it holds still as the day count changes width.
        if left < edge:
            x, x1 = edge, edge + pre
            anchor1, anchor2 = 'l' + anchor1[1], 'l' + anchor2[1]
        else:
            x, x1 = c.img.width - edge, c.img.width - edge - post
            anchor1, anchor2 = 'r' + anchor1[1], 'r' + anchor2[1]
    for _ in range(40):
        b1 = c.draw.textbbox((x1, y1), line1, font=font1, anchor=anchor1)
        b1 = (b1[0] - pre, b1[1], b1[2] + post, b1[3])
        b2 = details_box(y2)
        box = (min(b1[0], b2[0]) - pad, min(b1[1], b2[1]) - pad, max(b1[2], b2[2]) + pad, max(b1[3], b2[3]) + pad)
        if not any(box[0] < o[2] and o[0] < box[2] and box[1] < o[3] and o[1] < box[3] for o in c.placed):
            break
        y1, y2 = y1 + step, y2 + step
    c.placed.append(box)
    tb = c.text((x1, y1), line1, LABEL_PT, t['ink2'] if muted else t['ink'], bold=not muted, anchor=anchor1)
    cap = c.draw.textbbox((x1, y1), 'H', font=font1, anchor=anchor1)  # center on capital height
    mid = (cap[1] + cap[3]) / 2
    if swatch:
        left = tb[0] - flag_gap - flag_h
        c.draw.rounded_rectangle([left, mid - flag_h / 2, left + flag_h, mid + flag_h / 2], radius=3 * SS,
                                 fill=swatch)
    if flag:
        draw_flag(c, flag, tb[2] + flag_gap, mid - flag_h / 2, flag_h)
    for k, text in enumerate(details):
        c.text((x, y2 + k * lh), text, DETAIL_PT, t['ink2'], anchor=anchor2)

# --- Data -------------------------------------------------------------------------------

def parse_time(s):
    return datetime.fromisoformat(s.replace('Z', '+00:00')) if s else None


def load_visits(path):
    with open(path, newline='') as f:
        return list(csv.DictReader(f))


def first_dockings(rows):
    """Flight URL -> its earliest docking time, so a vehicle that moved ports keeps its original
    arrival date and day count."""
    first = {}
    for r in rows:
        url, docked = r.get('flight_url'), parse_time(r.get('docking'))
        if url and docked and (url not in first or docked < first[url]):
            first[url] = docked
    return first


def occupancy_on(path_or_rows, when):
    """Port name -> the visit in progress at `when`, plus ports we can't place."""
    rows = load_visits(path_or_rows) if isinstance(path_or_rows, (str, Path)) else path_or_rows
    found, skipped = {}, []
    first = first_dockings(rows)
    for row in rows:
        row = dict(row)
        docked, departed = parse_time(row['docking']), parse_time(row['departure'])
        if not docked or docked > when or (departed and departed <= when):
            continue
        port = resolve_port(row['port'], docked)
        if port not in PORTS or not port_open(port, modules_present(when)):
            skipped.append(f"{short_name(row['vehicle'])} at {row['port']}")
            continue
        arrived = first.get(row.get('flight_url'), docked)
        days = (when - arrived).total_seconds() / 86400
        row['detail'] = f'docked {arrived:%b %-d, %Y} · {days:.0f} days'
        if port not in found or parse_time(found[port]['docking']) < docked:
            found[port] = row
    return found, skipped


def main(argv=None):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--template', action='store_true', help='draw the blank template with every port labeled')
    ap.add_argument('--date', type=lambda s: datetime.fromisoformat(s).replace(tzinfo=timezone.utc),
                    help='show the station on this date, YYYY-MM-DD (default: now)')
    ap.add_argument('-i', '--input', type=Path, default=Path('docking_events.csv'),
                    help='CSV from iss-docking-events (default: docking_events.csv)')
    ap.add_argument('-o', '--output', type=Path,
                    help='image to write (default: iss_template.png or iss_status_YYYY-MM-DD.png)')
    ap.add_argument('--light', action='store_true', help='white background instead of black')
    ap.add_argument('--color-by', choices=('mission', 'agency'), default='mission',
                    help='color vehicles by mission type (crew / cargo that returns / cargo that burns up) '
                         'or by agency (default: mission)')
    args = ap.parse_args(argv)
    theme = 'light' if args.light else 'black'
    images = vehicle_images_dir()

    if args.template:
        out = args.output or Path('iss_template.png')
        render({}, out, 'ISS visiting-vehicle ports', theme, images, template=True)
        print(f'Template with {sum(port_open(p, modules_present()) for p in PORTS)} ports written to {out}')
        return

    when = args.date or now
    if not args.input.exists():
        sys.exit(f'{args.input} not found. Run iss-docking-events first.')
    occupancy, skipped = occupancy_on(args.input, when)
    out = args.output or Path(f'iss_status_{when:%Y-%m-%d}.png')
    render(occupancy, out, f'ISS visiting vehicles on {when:%b %-d, %Y}', theme, images,
           color_by=args.color_by, when=when)
    groups = modules_present(when)
    print(f'{len(occupancy)} vehicles at {sum(port_open(p, groups) for p in PORTS)} ports written to {out}')
    for s in skipped:
        print(f'Skipped (port not on the station then): {s}', file=sys.stderr)


if __name__ == '__main__':
    main()
