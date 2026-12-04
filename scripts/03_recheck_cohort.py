#!/usr/bin/env python3
'''Re-check stored pools at their checkpoints (1, 3 and 7 days of age) in one pass.

Usage
  python3 scripts/03_recheck_cohort.py --dry-run              show how many checks are due
  python3 scripts/03_recheck_cohort.py                        run due checks
  python3 scripts/03_recheck_cohort.py --import-probe-cohort  add the probe 01 pools (1 day old when sampled)
  python3 scripts/03_recheck_cohort.py --db PATH              use another database file (tests)
'''
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import cohort  # noqa: E402
import common  # noqa: E402


def option(name):
    if name in sys.argv:
        index = sys.argv.index(name)
        if index + 1 < len(sys.argv):
            return sys.argv[index + 1]
    return None


def main():
    cfg = common.load_config()
    path = option('--db') or os.path.join(common.ROOT, cfg['cohort']['db_path'])
    db = cohort.init_db(path)
    if '--import-probe-cohort' in sys.argv:
        print('imported', cohort.import_probe_cohort(cfg, db), 'pools from probe 01')
        return
    dry = '--dry-run' in sys.argv
    key = None if dry else common.load_key(cfg)
    print(cohort.recheck_due(cfg, key, db, dry_run=dry))


if __name__ == '__main__':
    main()
