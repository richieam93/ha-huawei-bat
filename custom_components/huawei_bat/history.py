"""Offline, experimental Huawei V200 parser and local historical archive.
Never treats diagnostic snapshots as live measurements or known alarm codes.
"""
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import gzip
import io
import json
import re
import sqlite3
import struct
import time
import zipfile

LIMIT = 64 * 1024 * 1024
MAX_FILES = 3000
MAX_ROWS = 100000
SN = re.compile(r'^[A-Za-z0-9-]{5,64}$')


def valid_sample(sn, epoch, cells):
    return (isinstance(sn, str) and SN.fullmatch(sn) and set(sn) != {'0'}
            and isinstance(epoch, int) and 1577836800 <= epoch <= 4102444800
            and isinstance(cells, (tuple, list)) and len(cells) == 16
            and all(type(v) is int and 1500 <= v <= 4500 for v in cells))


def limited(f, budget):
    b = f.read(min(LIMIT, budget[0]) + 1)
    budget[0] -= len(b)
    if budget[0] < 0:
        raise ValueError('Archiv überschreitet 64 MiB Entpacklimit')
    return b


def decode_zip(blob):
    budget = [LIMIT]
    counter = [MAX_FILES]
    rows = []
    def unpack(b):
        if b[:2] == b'\x1f\x8b':
            with gzip.GzipFile(fileobj=io.BytesIO(b)) as f:
                return limited(f, budget)
        return b
    def walk(data, depth=0):
        if depth > 5:
            raise ValueError('ZIP zu tief verschachtelt')
        # Group by parent directory, never extract untrusted paths.
        groups = defaultdict(dict)
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for info in z.infolist():
                if info.is_dir():
                    continue
                counter[0] -= 1
                if counter[0] < 0:
                    raise ValueError('Zu viele ZIP-Einträge')
                name = info.filename.replace('\\', '/')
                parent, _, leaf = name.rpartition('/')
                if leaf.lower().endswith('.zip'):
                    with z.open(info) as f:
                        walk(limited(f, budget), depth + 1)
                elif leaf in ('run_log.gz', 'bms_alarm_log.gz'):
                    if leaf in groups[parent]:
                        raise ValueError('Mehrdeutiger Archivinhalt')
                    with z.open(info) as f:
                        groups[parent][leaf] = limited(f, budget)
        for files in groups.values():
            if not {'run_log.gz', 'bms_alarm_log.gz'} <= files.keys():
                continue
            mapping = defaultdict(set)
            txt = unpack(files['run_log.gz']).decode('utf8', 'replace')
            for sn, uid in re.findall(r'Esn\s*[= ]\s*([A-Za-z0-9]+)[, ]+Id\s*[= ]\s*(?:0x)?([0-9a-fA-F]{8})\b', txt):
                mapping[int(uid, 16)].add(sn)
            b = unpack(files['bms_alarm_log.gz'])
            if len(b) < 12 or b[:4] != b'V200' or len(b) != 12 + struct.unpack_from('<I', b, 4)[0] * 132:
                raise ValueError('Unbekanntes V200-Alarmformat')
            for off in range(12, len(b), 132):
                uid, _, epoch = struct.unpack_from('<III', b, off)
                sns = mapping.get(uid, set())
                if len(sns) != 1:
                    continue
                sn = next(iter(sns))
                cells = struct.unpack_from('<16H', b, off + 40)
                if valid_sample(sn, epoch, cells):
                    rows.append((sn, epoch, cells))
                    if len(rows) > MAX_ROWS:
                        raise ValueError('Zu viele Datensätze')
    walk(blob)
    return rows


def read_old_database(path):
    # v0.8 samples table only; no executable SQL from source.
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as c:
        rows = c.execute('SELECT sn, epoch, values_json FROM samples LIMIT ?', (MAX_ROWS + 1,)).fetchall()
    if len(rows) > MAX_ROWS:
        raise ValueError('Zu viele Datensätze')
    result = []
    for sn, epoch, raw in rows:
        cells = json.loads(raw)
        if valid_sample(sn, epoch, cells):
            result.append((sn, epoch, cells))
    return result


def connect(path):
    c = sqlite3.connect(path, timeout=15)
    c.execute('CREATE TABLE IF NOT EXISTS samples (sn TEXT NOT NULL, epoch INTEGER NOT NULL, cells TEXT NOT NULL, PRIMARY KEY(sn,epoch,cells))')
    return c


def import_file(config_dir, filename):
    root = Path(config_dir) / 'huawei_bat_import'
    root.mkdir(exist_ok=True)
    if not filename or Path(filename).name != filename or '/' in filename or '\\' in filename:
        raise ValueError('Nur Dateiname zulässig')
    path = root / filename
    if path.is_symlink() or not path.is_file() or path.stat().st_size > LIMIT:
        raise ValueError('Datei fehlt, ist zu gross oder ein Symlink')
    if path.suffix.lower() == '.zip':
        rows = decode_zip(path.read_bytes())
    elif path.suffix.lower() in ('.sqlite3', '.db'):
        rows = read_old_database(path.resolve())
    else:
        raise ValueError('Nur ZIP und SQLite erlaubt')
    if not rows:
        raise ValueError('Keine eindeutig zugeordneten plausiblen Zellwerte')
    with closing(connect(Path(config_dir) / 'huawei_bat_history.sqlite3')) as c, c:
        before = c.total_changes
        c.executemany('INSERT OR IGNORE INTO samples VALUES (?, ?, ?)', ((sn, epoch, json.dumps(list(cells), separators=(',', ':'))) for sn, epoch, cells in rows))
        added = c.total_changes - before
    return added, load_history(config_dir)


def load_history(config_dir):
    path = Path(config_dir) / 'huawei_bat_history.sqlite3'
    if not path.exists():
        return {}
    result = {}
    cutoff = int(time.time()) - 30 * 86400
    with closing(connect(path)) as c:
        for sn, last, n in c.execute('SELECT sn, MAX(epoch), COUNT(*) FROM samples GROUP BY sn'):
            latest = c.execute('SELECT cells FROM samples WHERE sn=? AND epoch=? ORDER BY cells', (sn, last)).fetchall()
            # Conflicting snapshots are kept in archive but not displayed as a definitive latest value.
            cells = json.loads(latest[0][0]) if len(latest) == 1 else None
            daily = {}
            for epoch, raw in c.execute('SELECT epoch,cells FROM samples WHERE sn=? AND epoch>=? ORDER BY epoch', (sn, cutoff)):
                v = json.loads(raw)
                day = datetime.fromtimestamp(epoch, timezone.utc).date().isoformat()
                lo, hi, delta = min(v), max(v), max(v) - min(v)
                old = daily.get(day, (lo, hi, delta))
                daily[day] = (min(lo, old[0]), max(hi, old[1]), max(delta, old[2]))
            result[sn] = {'cells_mv': cells, 'sample_time_utc': datetime.fromtimestamp(last, timezone.utc).isoformat(),
                          'sample_count': n, 'conflict': len(latest) > 1,
                          'daily_30d': [{'day': d, 'min_mv': v[0], 'max_mv': v[1], 'max_delta_mv': v[2]} for d, v in daily.items()]}
    return result
