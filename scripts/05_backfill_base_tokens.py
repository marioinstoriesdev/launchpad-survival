"""Amendment A1: fill base_token for pools captured before the amendment, through pools/multi."""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common
import cohort


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--db')
    args = ap.parse_args()
    cfg = common.load_config()
    key = common.load_key(cfg)
    db = cohort.init_db(args.db or os.path.join(common.ROOT, cfg['cohort']['db_path']))
    size = cfg['token_check']['backfill_batch_size']
    rows = [r[0] for r in db.execute("select address from pools where base_token is null")]
    done = missing = failed = 0
    for start in range(0, len(rows), size):
        batch = rows[start:start + size]
        code, found = cohort.fetch_batch(cfg, key, batch)
        if code != 200:
            failed += len(batch)
            continue
        for address in batch:
            pool = found.get(address)
            if pool and pool['base_token']:
                db.execute('update pools set base_token = ? where address = ?', (pool['base_token'], address))
                done += 1
            else:
                missing += 1
        db.commit()
        time.sleep(cfg['api']['delay_between_calls_s'])
    print('backfill candidates', len(rows), 'mapped', done, 'not_indexed', missing, 'failed_batches_pools', failed)


if __name__ == '__main__':
    main()
