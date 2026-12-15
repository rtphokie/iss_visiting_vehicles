"""Gather visiting-vehicle docking events from The Space Devs' Launch Library 2 API.

Defaults to every vehicle that was at the ISS during the previous 12 months:
vehicles that docked in the window, plus any that docked earlier and were still
there when the window opened.

Events are cached in docking_cache.json. A run only asks the API for dockings
since the last run and for vehicles that were still docked, so most runs cost
1-2 requests whatever the window. Fully past events are never re-fetched;
--refresh rebuilds the cache to pick up upstream corrections.

The API key is read from the macOS Keychain (generic password, service
"spacedevs-ll2") or the LL2_API_KEY environment variable. It is a production
key: lldev.thespacedevs.com rejects it, so --dev sends no key.
"""
import argparse
import csv
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from tqdm import tqdm

HOSTS = {'prod': 'https://ll.thespacedevs.com', 'dev': 'https://lldev.thespacedevs.com'}
API = '/2.3.0'
KEYCHAIN_SERVICE = 'spacedevs-ll2'
ISS_ID = 4
PAGE_SIZE = 100
MODE = 'detailed'  # includes each launch's time (net), which the animation uses
CACHE = Path('docking_cache.json')
REFETCH_DAYS = 30  # re-check recent dockings: LL2 sometimes adds events after the fact

session = requests.Session()
session.headers['User-Agent'] = 'iss-visiting-vehicles/1.0'


class RateLimited(Exception):
    pass


requests_made = 0


def api_key():
    if key := os.environ.get('LL2_API_KEY'):
        return key
    try:
        out = subprocess.run(['security', 'find-generic-password', '-s', KEYCHAIN_SERVICE, '-w'],
                             capture_output=True, text=True, check=True)
        return out.stdout.strip() or None
    except (OSError, subprocess.CalledProcessError):
        return None


def get(url, params=None):
    global requests_made
    requests_made += 1
    r = session.get(url, params=params, timeout=60)
    if r.status_code == 429:
        raise RateLimited(r.json().get('detail', r.text) if r.headers.get('Content-Type', '').startswith(
            'application/json') else r.text)
    r.raise_for_status()
    return r.json()


def fetch_pages(base, params, desc):
    """Yield every result across pages, with a progress bar."""
    url, params = f'{base}{API}/docking_events/', {**params, 'format': 'json', 'mode': MODE,
                                                    'limit': PAGE_SIZE}
    with tqdm(desc=desc, unit='event', leave=False) as bar:
        while url:
            data = get(url, params)
            bar.total = data['count']
            yield from data['results']
            bar.update(len(data['results']))
            url, params = data['next'], None  # 'next' already carries the query


def fmt(d):
    return d.strftime('%Y-%m-%dT%H:%M:%SZ')


def fetch_range(base, common, desc, gte, lt=None):
    """Every event docked at or after gte (and before lt, if given)."""
    params = {**common, 'docking__gte': fmt(gte), 'ordering': 'docking'}
    if lt:
        params['docking__lt'] = fmt(lt)
    return list(fetch_pages(base, params, desc))


def fetch_still_present(base, common, at):
    """Events docked before `at` that were still there at `at`. Stays are under ~1 year,
    so the most recent page of earlier dockings is enough."""
    data = get(f'{base}{API}/docking_events/', {**common, 'docking__lt': fmt(at), 'ordering': '-docking',
                                                 'format': 'json', 'mode': MODE, 'limit': PAGE_SIZE})
    return [e for e in data['results'] if e['departure'] is None or parse_time(e['departure']) >= at]


def load_cache():
    try:
        return json.loads(CACHE.read_text())
    except FileNotFoundError:
        return {}
    except ValueError:
        print(f'{CACHE} is unreadable; rebuilding it.', file=sys.stderr)
        return {}


def save_cache(cache):
    tmp = CACHE.with_suffix('.json.part')
    tmp.write_text(json.dumps(cache, indent=1))
    tmp.replace(CACHE)


def slim(e):
    """Keep only the launch fields we use: detailed mode returns the whole rocket, pad and mission."""
    for key in ('flight_vehicle_chaser', 'payload_flight_chaser'):
        if (f := e.get(key)) and isinstance(f.get('launch'), dict):
            f['launch'] = {k: f['launch'].get(k) for k in ('id', 'url', 'name', 'net')}
    return e


def update(section, base, station_id, start, now):
    """Bring a cache section up to date for a window starting at `start`.

    The section holds every event that was at the station at any time from
    coverage_start until fetched_through.
    """
    common = {'space_station_target__id': station_id} if station_id else {}
    events = section['events']

    def put(found):
        for e in found:
            events[str(e['id'])] = slim(e)

    coverage = parse_time(section.get('coverage_start'))
    if coverage is None:
        put(fetch_range(base, common, 'Fetching', start))
        put(fetch_still_present(base, common, start))
        section['coverage_start'] = fmt(start)
    else:
        if start < coverage:  # window reaches further back than the cache
            put(fetch_range(base, common, 'Backfilling', start, lt=coverage))
            put(fetch_still_present(base, common, start))
            section['coverage_start'] = fmt(start)
        # New dockings since the last run, plus everything that was still docked then,
        # so departures get filled in.
        since = parse_time(section['fetched_through']) - timedelta(days=REFETCH_DAYS)
        still_docked = [parse_time(e['docking']) for e in events.values() if not e['departure'] and e['docking']]
        since = min([since, *still_docked])
        found = fetch_range(base, common, 'Updating', since)
        # Anything cached in that range that the API no longer returns was deleted or corrected upstream.
        returned = {str(e['id']) for e in found}
        for eid in [i for i, e in events.items() if e['docking'] and parse_time(e['docking']) >= since
                    and i not in returned]:
            del events[eid]
        put(found)
    section['fetched_through'] = fmt(now)


def select(events, start, end):
    """Events that were at the station at any time in [start, end]."""
    out = [e for e in events if e['docking'] and parse_time(e['docking']) <= end
           and (not e['departure'] or parse_time(e['departure']) >= start)]
    return sorted(out, key=lambda e: e['docking'])


def show_limits(base):
    data = get(f'{base}{API}/api-throttle/', {'format': 'json'})
    print(f"API usage: {data['current_use']} of {data['your_request_limit']} requests per "
          f"{data['limit_frequency_secs'] // 60} min"
          + (f"; next request allowed in {data['next_use_secs']} s" if data['next_use_secs'] else ''))


def parse_time(s):
    return datetime.fromisoformat(s.replace('Z', '+00:00')) if s else None


def chaser(e):
    """Name, serial, vehicle type, agency, launch and flight URL of whatever docked."""
    if f := e.get('flight_vehicle_chaser'):
        craft = f.get('spacecraft') or {}
        config = craft.get('spacecraft_config') or {}
        return {'vehicle': craft.get('name'), 'serial_number': craft.get('serial_number'),
                'vehicle_config': config.get('name'), 'vehicle_type': (config.get('type') or {}).get('name'),
                'agency': (config.get('agency') or {}).get('name'),
                'launch': (f.get('launch') or {}).get('name'), 'launch_time': (f.get('launch') or {}).get('net'),
                'mission_end': f.get('mission_end'), 'flight_url': f.get('url')}
    if p := e.get('payload_flight_chaser'):
        payload = p.get('payload') or {}
        return {'vehicle': payload.get('name'), 'vehicle_type': (payload.get('type') or {}).get('name'),
                'agency': (payload.get('operator') or payload.get('manufacturer') or {}).get('name'),
                'launch': (p.get('launch') or {}).get('name'), 'launch_time': (p.get('launch') or {}).get('net'),
                'mission_end': p.get('mission_end'), 'flight_url': p.get('url')}
    if s := e.get('space_station_chaser'):
        return {'vehicle': s.get('name'), 'vehicle_type': 'Space station module'}
    return {}


COLUMNS = ['id', 'docking', 'departure', 'days_docked', 'station', 'port', 'vehicle', 'serial_number',
           'vehicle_config', 'vehicle_type', 'agency', 'launch', 'launch_time', 'mission_end', 'flight_url']


def flatten(e, now):
    docked, departed = parse_time(e['docking']), parse_time(e['departure'])
    location = e.get('docking_location') or {}
    station = (e.get('space_station_target') or location.get('spacestation') or {}).get('name')
    days = ((departed or now) - docked).total_seconds() / 86400 if docked else None
    return {'id': e['id'], 'docking': e['docking'], 'departure': e['departure'],
            'days_docked': f'{days:.1f}' if days is not None else '', 'station': station,
            'port': location.get('name'), **chaser(e)}


def parse_date(s):
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)


def main(argv=None):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--start', type=parse_date, help='window start, YYYY-MM-DD (default: 12 months ago)')
    ap.add_argument('--end', type=parse_date, help='window end, YYYY-MM-DD (default: now)')
    ap.add_argument('--station-id', type=int, default=ISS_ID,
                    help=f'LL2 space station id (default: {ISS_ID}, the ISS; 0 for all stations)')
    ap.add_argument('-o', '--output', type=Path, default=Path('docking_events.csv'),
                    help='output file; .csv for a flat table, .json for the full API records '
                         '(default: docking_events.csv)')
    ap.add_argument('--dev', action='store_true',
                    help='use lldev.thespacedevs.com (sample data, no key) instead of production')
    ap.add_argument('--refresh', action='store_true',
                    help=f'ignore {CACHE} and fetch everything again (picks up upstream corrections)')
    ap.add_argument('--offline', action='store_true', help=f'use only {CACHE}; make no API requests')
    ap.add_argument('--limits', action='store_true', help='show your API rate limit and usage, then exit')
    args = ap.parse_args(argv)
    end = args.end or now
    start = args.start or end - timedelta(days=365)

    base = HOSTS['dev' if args.dev else 'prod']
    if not args.dev:
        if key := api_key():
            session.headers['Authorization'] = f'Token {key}'
        else:
            print(f'No API key in Keychain service "{KEYCHAIN_SERVICE}" or LL2_API_KEY; '
                  'using the anonymous rate limit.', file=sys.stderr)

    if args.limits:
        try:
            show_limits(base)
        except requests.RequestException as e:
            sys.exit(f'API request failed: {e}')
        return

    cache = load_cache()
    key = f'{base}|station={args.station_id}'
    section = {} if args.refresh else cache.get(key, {})
    if section and section.get('mode') != MODE and not args.offline:
        print('Cache predates launch times; rebuilding it once.')
        section = {}
    section.setdefault('events', {})
    print(f'Docking events {start:%Y-%m-%d} to {end:%Y-%m-%d} from {base}')
    if args.offline:
        coverage = parse_time(section.get('coverage_start'))
        if coverage is None or start < coverage:
            sys.exit(f'{CACHE} does not cover {start:%Y-%m-%d}; run without --offline first.')
        print(f'Offline: using {CACHE} as of {section["fetched_through"]}')
    else:
        try:
            update(section, base, args.station_id, start, now)
            section['mode'] = MODE
        except RateLimited as e:
            sys.exit(f'Rate limited by the API: {e}. The cache was not changed.')
        except requests.RequestException as e:
            sys.exit(f'API request failed: {e}. The cache was not changed.')
        cache[key] = section
        save_cache(cache)
    events = select(section['events'].values(), start, end)

    if args.output.suffix.lower() == '.json':
        args.output.write_text(json.dumps(events, indent=1))
    else:
        with args.output.open('w', newline='') as f:
            w = csv.DictWriter(f, COLUMNS, extrasaction='ignore')
            w.writeheader()
            w.writerows(flatten(e, now) for e in events)
    print(f'{len(events)} docking events written to {args.output} '
          f'({requests_made} API request{"" if requests_made == 1 else "s"}; '
          f'{len(section["events"])} events cached)')
    if requests_made and not args.dev:
        try:
            show_limits(base)
        except requests.RequestException:
            pass


if __name__ == '__main__':
    main()
