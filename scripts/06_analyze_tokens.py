#!/usr/bin/env python3
'''Amendments A1 and A2 analysis: alive share per launchpad, with the token as the unit.

Read-only on cohort.db. All rules come from config.yaml (study, study_a1, analysis).
Per checkpoint it reports, for each launchpad with enough tokens (others are grouped):
  - primary: alive share over all validly checked tokens (a token not returned counts as not alive)
  - secondary: alive share among tokens still returned by the API
  - sensitivity: the same primary share at each sensitivity threshold
  - Wilson interval for every share
A check is valid only if it was made within max_check_delay_hours after the checkpoint.

Usage  python3 scripts/06_analyze_tokens.py [--db PATH] [--out DIR]
'''
import csv
import datetime
import json
import math
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402


def option(name):
    if name in sys.argv:
        index = sys.argv.index(name)
        if index + 1 < len(sys.argv):
            return sys.argv[index + 1]
    return None


def wilson(k, n, z):
    if n == 0:
        return (None, None)
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (round(centre - half, 4), round(centre + half, 4))


def share(k, n, z):
    if n == 0:
        return {'k': 0, 'n': 0, 'share': None, 'ci_low': None, 'ci_high': None}
    low, high = wilson(k, n, z)
    return {'k': k, 'n': n, 'share': round(k / n, 4), 'ci_low': low, 'ci_high': high}


def main():
    cfg = common.load_config()
    study = cfg['study']
    a2 = cfg['study_a2']
    z = cfg['analysis']['ci_z']
    path = option('--db') or os.path.join(common.ROOT, cfg['cohort']['db_path'])
    out_dir = option('--out') or os.path.join(common.ROOT, cfg['analysis']['out_dir'])
    db = sqlite3.connect('file:' + path + '?mode=ro', uri=True, timeout=30)

    tokens = {}
    for token, dex, created in db.execute(
            'select base_token, dex_id, min(created_at) from pools '
            "where source = 'new_pools' and base_token is not null and created_at is not null group by base_token"):
        tokens[token] = (dex or 'unknown', created)
    unmapped = db.execute("select count(*) from pools where source = 'new_pools' and base_token is null").fetchone()[0]

    limit_h = study['max_check_delay_hours']
    thresholds = [study['alive_reserve_usd']] + list(study['sensitivity_reserve_usd'])
    result = {'unit': 'token', 'tokens_in_cohort': len(tokens), 'pools_without_base_token': unmapped,
              'alive_reserve_usd': study['alive_reserve_usd'], 'sensitivity_usd': study['sensitivity_reserve_usd'],
              'min_tokens_per_launchpad': study['min_pools_per_launchpad'], 'active_volume_usd': a2['active_volume_usd'], 'checkpoints': {}}
    rows_csv = []

    for days in study['checkpoints_days']:
        valid, late = [], 0
        for token, ts, present, reserve, volume in db.execute(
                'select base_token, ts_utc, present, total_reserve_usd, volume_h24 from token_checks where checkpoint_days = ?', (days,)):
            if token not in tokens:
                continue
            dex, created = tokens[token]
            due = common.parse_ts(created) + datetime.timedelta(days=days)
            delay_h = (common.parse_ts(ts) - due).total_seconds() / 3600.0
            if delay_h < 0 or delay_h > limit_h:
                late += 1
                continue
            valid.append((dex, present, reserve, volume))
        counts = {}
        for dex, _, _, _ in valid:
            counts[dex] = counts.get(dex, 0) + 1
        group = {}
        for dex, present, reserve, volume in valid:
            name = dex if counts[dex] >= study['min_pools_per_launchpad'] else study['other_group_label']
            group.setdefault(name, []).append((present, reserve, volume))
        block = {'valid_checks': len(valid), 'excluded_late_or_early': late, 'launchpads': {}}
        for name, items in sorted(group.items(), key=lambda kv: -len(kv[1])):
            n = len(items)
            listed = [r for p, r, v in items if p]
            entry = {'tokens': n, 'listed': len(listed), 'primary': {}, 'secondary_listed': {}}
            for usd in thresholds:
                alive = sum(1 for p, r, v in items if p and r is not None and r >= usd)
                entry['primary'][str(usd)] = share(alive, n, z)
                alive_listed = sum(1 for r in listed if r is not None and r >= usd)
                entry['secondary_listed'][str(usd)] = share(alive_listed, len(listed), z)
            entry['active'] = {}
            for vol_usd in a2['active_volume_usd']:
                act = sum(1 for p, r, v in items if p and v is not None and v >= vol_usd)
                entry['active'][str(vol_usd)] = share(act, n, z)
            reserves = sorted(r for p, r, v in items if p and r is not None)
            entry['reserve_diagnostic'] = {
                'median_reserve_usd': round(reserves[len(reserves) // 2], 2) if reserves else None,
                'share_zero_or_missing': round(sum(1 for p, r, v in items if not p or not r) / n, 4)}
            block['launchpads'][name] = entry
            prim = entry['primary'][str(study['alive_reserve_usd'])]
            act_main = entry['active'][str(a2['active_volume_usd'][0])]
            rows_csv.append([days, name, n, len(listed), prim['k'], prim['share'], prim['ci_low'], prim['ci_high'],
                             act_main['k'], act_main['share'], act_main['ci_low'], act_main['ci_high']])
        result['checkpoints'][str(days)] = block

    os.makedirs(out_dir, exist_ok=True)
    stem = cfg['analysis']['file_stem']
    with open(os.path.join(out_dir, stem + '.json'), 'w') as handle:
        json.dump(result, handle, indent=2)
    with open(os.path.join(out_dir, stem + '.csv'), 'w', newline='') as handle:
        writer = csv.writer(handle)
        writer.writerow(['checkpoint_days', 'launchpad', 'tokens', 'listed', 'alive', 'alive_share', 'ci_low', 'ci_high',
                         'active', 'active_share', 'active_ci_low', 'active_ci_high'])
        writer.writerows(rows_csv)
    for days, block in result['checkpoints'].items():
        print('checkpoint', days, 'valid checks', block['valid_checks'], 'excluded', block['excluded_late_or_early'],
              'launchpad groups', len(block['launchpads']))


if __name__ == '__main__':
    main()
