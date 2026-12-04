'''Forward cohort store: record new pools when they appear, then re-check the same pools later.

Tables
  pools   one row per pool, written once when first seen (creation time, launchpad, first reserve)
  polls   one row per poll of the new pools list, with an overlap flag to expose coverage gaps
  checks  one row per pool and checkpoint: still returned by the API (present) and its reserve
'''
import datetime
import json
import os
import sqlite3
import time

import common

SCHEMA = '''
create table if not exists pools (
  address text primary key,
  first_poll integer,
  first_seen_utc text,
  created_at text,
  dex_id text,
  name text,
  reserve_first real,
  volume_h24_first real,
  source text
);
create table if not exists polls (
  poll_id integer primary key autoincrement,
  ts_utc text,
  pages integer,
  fresh integer,
  prior_seen integer,
  overlap integer,
  status text
);
create table if not exists checks (
  address text,
  checkpoint_days integer,
  ts_utc text,
  age_hours real,
  present integer,
  reserve_usd real,
  volume_h24 real,
  primary key (address, checkpoint_days)
);
create table if not exists token_checks (
  base_token text,
  checkpoint_days integer,
  ts_utc text,
  present integer,
  total_reserve_usd real,
  volume_h24 real,
  primary key (base_token, checkpoint_days)
);
create index if not exists ix_pools_created on pools (created_at);
'''


def init_db(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    db = sqlite3.connect(path, timeout=60)
    db.execute('pragma journal_mode = wal')
    db.executescript(SCHEMA)
    columns = [row[1] for row in db.execute('pragma table_info(pools)')]
    if 'base_token' not in columns:
        db.execute('alter table pools add column base_token text')
    db.execute('create index if not exists ix_pools_token on pools (base_token)')
    db.commit()
    return db


def parse_pool(item):
    attrs = item.get('attributes') or {}
    dex = ((item.get('relationships') or {}).get('dex') or {}).get('data') or {}
    return {
        'address': attrs.get('address'),
        'created_at': attrs.get('pool_created_at'),
        'dex_id': dex.get('id'),
        'name': attrs.get('name'),
        'reserve': common.to_float(attrs.get('reserve_in_usd')),
        'volume_h24': common.to_float((attrs.get('volume_usd') or {}).get('h24')),
        'base_token': ((((item.get('relationships') or {}).get('base_token') or {}).get('data') or {})
                       .get('id') or '').split('_', 1)[-1] or None,
    }


def poll_once(cfg, key, db):
    c = cfg['cohort']
    path = c['new_pools_path'].format(network=cfg['network'])
    poll_id = db.execute('select coalesce(max(poll_id), 0) from polls').fetchone()[0] + 1
    stamp = common.iso(common.now_utc())
    pages = fresh = prior = overlap = 0
    status = 'ok'
    for page in range(1, c['max_pages_per_poll'] + 1):
        params = {'page': page}
        if c.get('include'):
            params['include'] = c['include']
        code, body = common.call(cfg, key, path, params)
        if code != 200:
            status = 'http_%s' % code
            break
        data = body.get('data') or []
        pages += 1
        if not data:
            overlap = 1
            break
        for item in data:
            pool = parse_pool(item)
            if not pool['address']:
                continue
            row = db.execute('select first_poll from pools where address = ?', (pool['address'],)).fetchone()
            if row is None:
                db.execute(
                    'insert into pools (address, first_poll, first_seen_utc, created_at, dex_id, name, '
                    'reserve_first, volume_h24_first, source, base_token) values (?,?,?,?,?,?,?,?,?,?)',
                    (pool['address'], poll_id, stamp, pool['created_at'], pool['dex_id'], pool['name'],
                     pool['reserve'], pool['volume_h24'], 'new_pools', pool['base_token']))
                fresh += 1
            elif row[0] is not None and 1 <= row[0] < poll_id:
                prior += 1
        if prior > 0:
            overlap = 1
            break
        time.sleep(cfg['api']['delay_between_calls_s'])
    # The very first poll has nothing to overlap with, so it is not a gap.
    flagged = 1 if (overlap or poll_id == 1) else 0
    db.execute(
        'insert into polls (ts_utc, pages, fresh, prior_seen, overlap, status) values (?,?,?,?,?,?)',
        (stamp, pages, fresh, prior, flagged, status))
    db.commit()
    return {'poll_id': poll_id, 'ts': stamp, 'pages': pages, 'fresh': fresh, 'prior_seen': prior,
            'overlap': flagged, 'status': status}


DUE_SQL = (
    'select address, created_at from pools '
    'where created_at is not null and created_at <= ? '
    'and address not in (select address from checks where checkpoint_days = ?) '
    'order by created_at limit ?'
)


def fetch_batch(cfg, key, addresses):
    c = cfg['cohort']
    path = c['multi_path'].format(network=cfg['network'], addresses=','.join(addresses))
    code, body = common.call(cfg, key, path, {})
    found = {}
    if code == 200:
        for item in body.get('data') or []:
            pool = parse_pool(item)
            if pool['address']:
                found[pool['address']] = pool
    return code, found


def recheck_due(cfg, key, db, dry_run=False):
    c = cfg['cohort']
    size = c['multi_batch_size']
    summary = {}
    for days in cfg['study']['checkpoints_days']:
        now = common.now_utc()
        cutoff = common.iso(now - datetime.timedelta(days=days))
        due = db.execute(DUE_SQL, (cutoff, days, c['recheck_max_pools_per_pass'])).fetchall()
        summary[days] = {'due': len(due), 'done': 0, 'failed_batches': 0}
        if dry_run:
            continue
        for start in range(0, len(due), size):
            batch = due[start:start + size]
            addresses = [row[0] for row in batch]
            code, found = fetch_batch(cfg, key, addresses)
            # An empty answer for a whole batch is suspicious: ask once more before trusting it.
            if code == 200 and not found and len(batch) >= c['suspect_batch_min_size']:
                time.sleep(5)
                code, found = fetch_batch(cfg, key, addresses)
            if code != 200:
                summary[days]['failed_batches'] += 1
                continue
            moment = common.now_utc()
            stamp = common.iso(moment)
            for address, created in batch:
                age_hours = (moment - common.parse_ts(created)).total_seconds() / 3600.0
                pool = found.get(address)
                db.execute(
                    'insert or ignore into checks values (?,?,?,?,?,?,?)',
                    (address, days, stamp, age_hours, 1 if pool else 0,
                     pool['reserve'] if pool else None, pool['volume_h24'] if pool else None))
            db.commit()
            summary[days]['done'] += len(batch)
            time.sleep(cfg['api']['delay_between_calls_s'])
    summary['tokens'] = recheck_tokens(cfg, key, db, dry_run)
    return summary


TOKEN_DUE_SQL = (
    'select base_token, min(created_at) from pools '
    'where base_token is not null and created_at is not null '
    'group by base_token having min(created_at) <= ? '
    'and base_token not in (select base_token from token_checks where checkpoint_days = ?) '
    'order by min(created_at) limit ?')


def fetch_tokens(cfg, key, mints):
    path = cfg['token_check']['multi_path'].format(network=cfg['network'], addresses=','.join(mints))
    code, body = common.call(cfg, key, path, {})
    found = {}
    if code == 200:
        for item in body.get('data') or []:
            attrs = item.get('attributes') or {}
            if attrs.get('address'):
                found[attrs['address']] = {
                    'reserve': common.to_float(attrs.get('total_reserve_in_usd')),
                    'volume_h24': common.to_float((attrs.get('volume_usd') or {}).get('h24'))}
    return code, found


def recheck_tokens(cfg, key, db, dry_run=False):
    """Amendment A1: token-level re-check (total reserve across all pools of the token)."""
    t = cfg['token_check']
    size = t['batch_size']
    summary = {}
    for days in cfg['study']['checkpoints_days']:
        cutoff = common.iso(common.now_utc() - datetime.timedelta(days=days))
        due = db.execute(TOKEN_DUE_SQL, (cutoff, days, t['max_per_pass'])).fetchall()
        summary[days] = {'due': len(due), 'done': 0, 'failed_batches': 0}
        if dry_run:
            continue
        for start in range(0, len(due), size):
            batch = due[start:start + size]
            mints = [row[0] for row in batch]
            code, found = fetch_tokens(cfg, key, mints)
            if code == 200 and not found and len(batch) >= cfg['cohort']['suspect_batch_min_size']:
                time.sleep(5)
                code, found = fetch_tokens(cfg, key, mints)
            if code != 200:
                summary[days]['failed_batches'] += 1
                continue
            stamp = common.iso(common.now_utc())
            for mint in mints:
                token = found.get(mint)
                db.execute(
                    'insert or ignore into token_checks values (?,?,?,?,?,?)',
                    (mint, days, stamp, 1 if token else 0,
                     token['reserve'] if token else None, token['volume_h24'] if token else None))
            db.commit()
            summary[days]['done'] += len(batch)
            time.sleep(cfg['api']['delay_between_calls_s'])
    return summary


def import_probe_cohort(cfg, db):
    '''Add the pools sampled at 1 day of age by probe 01 as a separate cohort (not seen at creation).'''
    root = common.ROOT
    with open(os.path.join(root, 'data', 'probe_01_raw.json')) as handle:
        raw = json.load(handle)
    with open(os.path.join(root, 'results', 'probe_01_summary.json')) as handle:
        run_utc = json.load(handle)['run_utc']
    source = cfg['cohort']['probe_cohort_source']
    added = 0
    for address, row in (raw.get('age_1d') or {}).items():
        if not row.get('created'):
            continue
        cursor = db.execute(
            'insert or ignore into pools (address, first_poll, first_seen_utc, created_at, dex_id, name, '
            'reserve_first, volume_h24_first, source) values (?,?,?,?,?,?,?,?,?)',
            (address, -1, run_utc, row['created'], row.get('dex'), None,
             row.get('reserve'), row.get('volume_h24'), source))
        added += cursor.rowcount
    db.commit()
    return added
