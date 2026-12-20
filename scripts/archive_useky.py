"""Persist only public, directional count and signed journey-time totals."""
from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path
import re
import tempfile
import time
from zoneinfo import ZoneInfo

from archive_provoz import HOUR, MAX_BYTES, SECTION_URL, STATUS, _stop, _unique, fetch

PRAGUE = ZoneInfo('Europe/Prague')
PREVIOUS_DAYS = 28
MAX_PAIRS = 1800


def _read(raw, keys):
    if len(raw) > MAX_BYTES:
        raise ValueError('Oversized payload')
    obj = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique)
    if (type(obj) is not dict or set(obj) != keys
            or type(obj['version']) is not int or obj['version'] != 1):
        raise ValueError('Unexpected schema')
    return obj


def _pairs(rows, multiplier=1):
    if type(rows) is not list or len(rows) > multiplier * MAX_PAIRS:
        raise ValueError('Invalid section list')
    pairs = {}
    for row in rows:
        if type(row) is not list or len(row) != 4:
            raise ValueError('Invalid section')
        origin, dest, n, delta = row
        if (not _stop(origin) or not _stop(dest) or origin == dest or (origin, dest) in pairs
                or type(n) is not int or not 1 <= n <= multiplier * 100000
                or type(delta) is not int or abs(delta) > n * 900):
            raise ValueError('Invalid section totals')
        pairs[origin, dest] = n, delta
    return pairs


def _slots(day, hour):
    # Resolve local wall time via a round trip, rejecting spring's missing hour.
    wall = datetime.fromisoformat(day + 'T' + hour + ':00:00')
    stamps = {int(wall.replace(tzinfo=PRAGUE, fold=f).timestamp()) for f in (0, 1)}
    return {t for t in stamps if datetime.fromtimestamp(t, PRAGUE).replace(tzinfo=None) == wall}


def incoming(raw, now):
    hours = _read(raw, {'version', 'hours'})['hours']
    if type(hours) is not dict or len(hours) > 12:
        raise ValueError('Invalid source window')
    grouped = {}
    for key, rows in hours.items():
        if not re.fullmatch(r'[1-9][0-9]{0,9}', key) or int(key) % HOUR or int(key) > now:
            raise ValueError('Invalid source UTC hour')
        pairs = _pairs(rows)
        if not pairs or now - int(key) >= 12 * HOUR:
            continue
        local = datetime.fromtimestamp(int(key), PRAGUE)
        target = grouped.setdefault(local.strftime('%H'), {}).setdefault(local.date().isoformat(), {})
        for pair, (n, delta) in pairs.items():
            # Two distinct UTC buckets can represent the same autumn 02:00.
            # Combine inside a single response, never sum overlapping downloads.
            old_n, old_delta = target.get(pair, (0, 0))
            target[pair] = n + old_n, delta + old_delta
    return grouped


def _archive(raw, hour, now):
    record = _read(raw, {'version', 'hour', 'days'})
    if record['hour'] != hour or type(record['days']) is not dict or len(record['days']) > PREVIOUS_DAYS + 1:
        raise ValueError('Unexpected archive hour or window')
    verified = {}
    for day, rows in record['days'].items():
        if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', day) or date.fromisoformat(day).isoformat() != day:
            raise ValueError('Invalid local date')
        slots = _slots(day, hour)
        if not slots or min(slots) > now:
            raise ValueError('Impossible local hour')
        verified[day] = _pairs(rows, len(slots))
    return verified


def _wire(hour, days):
    # Compact rows, stable order and one date per line for small Git diffs.
    encoded = []
    for day, pairs in sorted(days.items()):
        rows = [[*key, *values] for key, values in sorted(pairs.items())]
        encoded.append(json.dumps(day) + ':' + json.dumps(rows, ensure_ascii=False, separators=(',', ':')))
    return ('{"version":1,"hour":"' + hour + '","days":{\n' + '\n,'.join(encoded) + '\n}}\n').encode('utf-8')


def save(raw, root=STATUS, now=None):
    """Validate all inputs and prepare changes before replacing any hour."""
    now = int(time.time() if now is None else now)
    updates = incoming(raw, now)
    if not updates:
        return []
    first = (datetime.fromtimestamp(now, PRAGUE).date() - timedelta(days=PREVIOUS_DAYS)).isoformat()
    root = Path(root)
    if root.is_symlink() or not root.is_dir():
        raise ValueError('Unexpected status path')
    changes = {}
    for i in range(24):
        hour = f'{i:02d}'
        target = root / ('useky-' + hour + '.json')
        old = {}
        if target.is_symlink():
            raise ValueError('Unexpected status path')
        if target.exists():
            if not target.is_file() or target.stat().st_size > MAX_BYTES:
                raise ValueError('Unexpected archive file')
            old = _archive(target.read_bytes(), hour, now)
        days = {day: rows.copy() for day, rows in old.items() if day >= first}
        for day, pairs in updates.get(hour, {}).items():
            merged = days.setdefault(day, {})
            for key, totals in pairs.items():
                if key not in merged or totals[0] > merged[key][0]:
                    merged[key] = totals
        if days != old:
            data = _wire(hour, days)
            _archive(data, hour, now)
            changes[target] = data
    temps = {}
    try:
        for target, data in changes.items():
            with tempfile.NamedTemporaryFile(dir=root, prefix='.useky-', delete=False) as handle:
                temps[target] = Path(handle.name)
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
        for target, temp in temps.items():
            os.replace(temp, target)
    finally:
        for path in temps.values():
            path.unlink(missing_ok=True)
    return list(changes)


if __name__ == '__main__':
    try:
        changed = save(fetch(SECTION_URL))
    except (OSError, ValueError, RecursionError, OverflowError):
        raise SystemExit('Section archive unavailable or invalid. Do not publish changes.') from None
    print('Updated section archives:', len(changed))
