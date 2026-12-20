"""Merge validated public tram aggregates into the rolling hourly archive."""
import json
import os
from pathlib import Path
import re
import tempfile
import time
import urllib.request

URL = 'https://api.kolejnik.cz/api/tram-stats'
SECTION_URL = 'https://api.kolejnik.cz/api/tram-sections?history=1'
STATUS = Path(__file__).resolve().parents[1] / 'status'
HOUR = 3600
WINDOW = 28 * 24
MAX_BYTES = 8 * 1024 * 1024
LETTERS = 'A-Za-zÁČĎÉĚÍŇÓŘŠŤÚŮÝŽáčďéěíňóřšťúůýž'
STOP = re.compile(rf"[{LETTERS}0-9 .,'’()–‑-]{{1,100}}")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError('Redirected response')


def fetch(url=URL):
    if url not in (URL, SECTION_URL):
        raise ValueError('Unexpected public statistics endpoint')
    request = urllib.request.Request(url, method='GET', headers={
        'Accept': 'application/json', 'Accept-Encoding': 'identity',
        'User-Agent': 'Kolejnik-public-stats/1', 'Cache-Control': 'no-cache',
    })
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=25) as response:
        headers = response.headers
        if (response.status != 200 or response.geturl() != url
                or headers.get_content_type() != 'application/json'
                or headers.get_content_charset('utf-8') != 'utf-8'
                or headers.get('Content-Encoding', 'identity').lower() != 'identity'):
            raise ValueError('Unexpected response')
        length = headers.get('Content-Length')
        if length is not None and not 0 < int(length) <= MAX_BYTES:
            raise ValueError('Invalid response length')
        raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES or length is not None and len(raw) != int(length):
            raise ValueError('Response length mismatch')
        return raw


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('Duplicate field')
    return obj


def _counter(n):
    return type(n) is int and n >= 0


def _delay(count, seconds, late):
    # Non-late reports can contribute at most 89 positive seconds apiece.
    return (all(_counter(n) for n in (count, seconds, late))
            and late <= count and 90 * late <= seconds <= 3600 * late + 89 * (count - late))


def _stop(name):
    return (isinstance(name, str) and name == name.strip() and STOP.fullmatch(name)
            and any(c.isalpha() for c in name))


def _validate_hour(key, hour, now):
    if not re.fullmatch(r'[1-9][0-9]{0,9}', key) or int(key) % HOUR:
        raise ValueError('Invalid UTC hour')
    if type(hour) is not dict or set(hour) != {'s', 't', 'l', 'p'}:
        raise ValueError('Invalid hour fields')
    start = int(key)
    stamp, samples, lines, segments = hour['t'], hour['s'], hour['l'], hour['p']
    if (not _counter(stamp) or not start <= stamp < start + HOUR or stamp > now + 5
            or not _counter(samples) or not 1 <= samples <= (stamp - start) // 60 + 1
            or type(lines) is not dict or not 1 <= len(lines) <= 99
            or type(segments) is not list or len(segments) > 12):
        raise ValueError('Invalid sample time, count or collection')
    totals = [0, 0, 0]
    for line, row in lines.items():
        if (not re.fullmatch(r'[1-9][0-9]?', line) or type(row) is not list
                or len(row) != 7 or not all(_counter(n) for n in row)
                or not _delay(*row[:3]) or row[3] != sum(row[4:])
                or not 1 <= row[0] + row[3] <= 1_000_000):
            raise ValueError('Invalid line totals')
        for i in range(3):
            totals[i] += row[i]
    seen = set()
    for row in segments:
        if (type(row) is not list or len(row) != 5
                or not _stop(row[0]) or not _stop(row[1]) or row[0] == row[1]
                or tuple(row[:2]) in seen or not _delay(*row[2:])
                or row[2] < 3 or row[4] < 1):
            raise ValueError('Invalid public section')
        seen.add(tuple(row[:2]))
        for i in range(3):
            totals[i] -= row[i + 2]
    if not _delay(*totals):
        raise ValueError('Sections are not a subset of the recorded delays')


def decode(raw, now):
    if len(raw) > MAX_BYTES:
        raise ValueError('Oversized payload')
    data = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique)
    if (type(data) is not dict or set(data) != {'version', 'hours'}
            or type(data['version']) is not int or data['version'] != 1
            or type(data['hours']) is not dict or len(data['hours']) > WINDOW):
        raise ValueError('Unexpected archive schema')
    for key, hour in data['hours'].items():
        _validate_hour(key, hour, now)
    return data['hours']


def _rank(hour):
    return hour['s'], hour['t']


def save(raw, root=STATUS, now=None):
    """Return True only after a validated, newer snapshot replaces the file."""
    now = int(time.time() if now is None else now)
    incoming = decode(raw, now)
    if not incoming:
        return False
    root = Path(root)
    target = root / 'provoz.json'
    if root.is_symlink() or not root.is_dir() or target.is_symlink():
        raise ValueError('Unexpected status path')
    old = {}
    if target.exists():
        if not target.is_file() or target.stat().st_size > MAX_BYTES:
            raise ValueError('Unexpected status file')
        old = decode(target.read_bytes(), now)
    first = (now // HOUR - WINDOW + 1) * HOUR
    latest = max(incoming, key=int)
    if int(latest) < first:
        return False
    if old:
        last = max(old, key=int)
        if (int(latest), *_rank(incoming[latest])) < (int(last), *_rank(old[last])):
            return False
    merged = {k: v for k, v in old.items() if int(k) >= first}
    for key, hour in incoming.items():
        if int(key) >= first and (key not in merged or _rank(hour) > _rank(merged[key])):
            merged[key] = hour
    if merged == old:
        return False
    payload = (json.dumps({'version': 1, 'hours': merged}, ensure_ascii=False,
                          sort_keys=True, separators=(',', ':')) + '\n').encode('utf-8')
    decode(payload, now)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=root, prefix='.provoz-', delete=False) as handle:
            temp = Path(handle.name)
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, target)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    return True


if __name__ == '__main__':
    try:
        changed = save(fetch())
    except (OSError, ValueError, RecursionError):
        raise SystemExit('Public statistics unavailable or invalid. Archive unchanged.') from None
    print('Public statistics updated.' if changed else 'No newer statistics.')
