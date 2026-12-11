# Launchpad Survival

Entry for the Long Tail hackathon (CoinGecko API x Superteam), Analytics track.

## Live results

https://chainlytics.dev/launchpad-survival  (rebuilt hourly by scripts/08_build_dashboard.py; Data by CoinGecko API)

## Question

Of the tokens launched on Solana, how many are still listed and still hold real liquidity
after 1, 3 and 7 days, and does it depend on the launchpad that created them?

## Status

Running. Probe 01 (data validity) is done. The forward collector has recorded every new
Solana pool since 2026-12-04 05:00 UTC and re-checks each token at 1, 3 and 7 days. The live page is
rebuilt hourly from the collector database. Three amendments are disclosed below (A1, A2, A3);
A2 and A3 were written after results had been seen.

Demo video (3 minutes): link added with the submission.

## Why a forward study

Probe 01 sampled Solana pools by creation age (1, 7, 30 and 60 days) with the onchain pools
megafilter. Its pre-registered rule (below) returned RETAINED. But that rule compared the share
of low-reserve pools, not how many pools the index keeps. The creation timestamps of the samples
show the index keeps far fewer old pools: the pools returned correspond to roughly 37,000 per
day at 1 day of age, 12,000 at 7 days, 580 at 30 days and 290 at 60 days (rates derived from
the creation times in each sample; launch volume also varies from day to day). A retrospective
survival study built on that index would be biased toward survivors.

The rule was not changed after the result. This note records what it did not measure.

The study therefore records pools when they appear and follows the same pools afterwards.

## Design (fixed before the first cohort was collected)

1. The collector (scripts/02_collect_new_pools.py) polls the network's new pools every
   30 seconds and stores each pool once: creation time, launchpad (dex id) and first reserve.
2. Every poll is logged. A poll that does not overlap with the previous ones is flagged as a
   possible coverage gap, so holes in the data are visible and not silent.
3. The tracker re-queries the stored pools by address at 1, 3 and 7 days of age. A pool the
   API no longer returns is recorded as absent.
4. The dashboard reads the resulting tables and always shows the sample size next to a figure.

## Definitions (fixed before any cohort outcome existed)

- Listed: the pools by address endpoint still returns the pool.
- Alive: listed and reserve_in_usd at or above 1,000 USD at the checkpoint. Figures at 100 and
  10,000 USD are reported as sensitivity levels.
- Primary metric: alive share over all tracked pools. A pool that disappeared from the index
  counts as not alive. Secondary metric: alive share among listed pools.
- Cohort: pools first seen within 60 minutes of their creation time.
- Launchpad: the dex id. Launchpads with fewer than 200 pools in the cohort are grouped as other.
- Checks made more than 12 hours after their checkpoint are excluded.
- The 10,000 USD level proposed earlier as a healthy pool is kept only as a sensitivity level.
  That choice was made after seeing the probe distribution (almost every pool is below it) and
  before any cohort outcome existed.

All values live in config.yaml. Results are never reported with thresholds chosen after
looking at them.

## Probe 01 decision rule (fixed before the first run)

Pools of Solana are sampled in four age windows (1, 7, 30 and 60 days). For each window the
share of pools with a reserve below 1,000 USD is computed over pools with a known reserve.

- Fewer than 200 pools with known reserve in the reference or test window: INCONCLUSIVE_SAMPLE.
- Share in the 1 day window below 20 percent: INCONCLUSIVE_REFERENCE.
- Share in the 30 day window at least 50 percent of the 1 day share: RETAINED.
- Otherwise: PRUNED, and the study uses forward tracking.

The summary is written to results/probe_01_summary.json. Raw samples stay local in data/.

## Setup

    python3 -m pip install pyyaml
    cp .env.example .env          # then put your CoinGecko API key in .env
    python3 scripts/01_data_validity_probe.py --dry-run
    python3 scripts/02_collect_new_pools.py --once      # one poll and a dry run of the checks
    python3 scripts/02_collect_new_pools.py             # collector, runs until stopped
    python3 scripts/03_recheck_cohort.py --dry-run      # how many checks are due
    python3 scripts/04_status.py                        # volume, gaps, capture lag, checks
    python3 scripts/06_analyze_tokens.py                # read-only analysis by launchpad, writes data/analysis/
    python3 scripts/07_validate_reserve.py              # compares reported reserves with the chain (Solana RPC in config.yaml)
    python3 scripts/08_build_dashboard.py               # static results page (output paths in config.yaml)

The API key is read from the environment variable named in config.yaml. Never commit .env.

CoinGecko plan: set api.plan in config.yaml (or the environment variable COINGECKO_PLAN) to demo for a
free Demo key or pro for a paid key. The collector and the checks work with both; probe 01 needs the
pools megafilter, which is a paid endpoint. A 401 or 403 stops the script with a message naming the plan.

Output paths: the page and its JSON go to data/public/ and data/analysis/ by default. The live site sets
LPS_OUT_HTML and LPS_OUT_JSON (names in config.yaml, block dashboard) to write elsewhere.

## Reproduce without a key

Each GitHub release carries a snapshot of the token-level checks (token_checks.csv.gz: token, launchpad,
creation and first-seen time, and each check). With it no API key and no collector are needed:

    mkdir -p data/snapshot && cp token_checks.csv.gz data/snapshot/
    python3 scripts/06_analyze_tokens.py --snapshot data/snapshot/token_checks.csv.gz
    python3 scripts/08_build_dashboard.py    # page in data/public/launchpad-survival.html

The live deployment writes the snapshot with python3 scripts/06_analyze_tokens.py --write-snapshot.

## How CoinGecko API is used

- Onchain pools megafilter (Analyst plan): probe 01, pools sampled by creation age.
- Onchain new pools by network: the collector, every new pool when it appears.
- Onchain pools by address (multi): the tracker, whether each stored pool is still returned
  and its reserve.
- Onchain tokens by address (multi): the token-level check at 1, 3 and 7 days (total reserve and 24 hour volume
  of the token across all its pools). This is what the analysis counts.

## How Solana is used

All pools and tokens analyzed are Solana pools indexed from Solana DEXes and launchpads.
The validation script reads the bonding curve accounts and the pool vaults directly from Solana (getAccountInfo,
getTokenAccountBalance) and compares them with what the index reports. That check is what showed the reported
reserve is not comparable across launchpads (Amendment A2).

## Data retention

The CoinGecko API data collected for this study (the local database, the token-level snapshot attached to the
GitHub release and the numbers on the live page) is deleted after the hackathon winners are announced, as the
organizers require. The code, the rules and the amendments stay.

## Attribution

Market data provided by the CoinGecko API.

## Amendments

Amendment A1 (2026-12-04 UTC, written before any day-1 result of the forward cohort was computed)

Problem found in an independent review: the pool is the wrong unit. A token that graduates (pump-fun to pumpswap,
meteora-dbc to meteora-damm-v2, raydium-launchlab to raydium) empties its first pool, so a pool-level rule counts the
success as a death, and graduation pools show up as if they were launchpads. This could invert the main comparison.

Changes, all recorded in config.yaml under token_check and study_a1 (nothing above them was edited, probe_01 included):
- Unit: the token (base token of the pool, stored at capture). Pools captured before this amendment get their token
  through a backfill while they are still indexed; the rest are reported as unmapped and excluded.
- Launchpad of a token: dex_id of its earliest pool seen by the collector.
- Alive: total reserve of the token across all its pools (tokens/multi, total_reserve_in_usd) at least the same
  alive_reserve_usd as before. A token not returned counts as not alive in the primary metric and is also reported
  without absent tokens, because absence can mean index pruning and not death.
- Pool-level metrics keep being recorded and are reported as secondary.
- Results are descriptive for one week and one market regime, with intervals by launch hour; no significance claims
  across launchpads unless a contrast is registered first.

Known limits that remain: absent from the index is not verified on chain, and the reported reserve is not independently
validated, so the alive threshold is reported with its sensitivity values.

### Amendment A2 (post hoc, written after the first day-1 results were seen)

- Finding that triggered it: the reserve reported by CoinGecko is not comparable across launchpads. Bonding curve
  launchpads (pump-fun, stonkfun, raydium-launchlab) report a near constant reserve of about 1,300 to 1,800 USD
  from the first check, while pumpswap, meteora-dbc and meteora-damm-v2 report zero or no reserve for most tokens
  that still trade. The alive threshold of Amendment A1 therefore measures the reporting convention of each
  launchpad and not survival.
- Added measure: active, a token with volume_h24 across its pools of at least 100 USD at the checkpoint
  (sensitivity 1 and 1000 USD, all in config.yaml under study_a2). It is the primary measure for comparing
  launchpads from this amendment on.
- Honest status: this definition was chosen after day-1 results existed, so it is exploratory and not
  pre-registered. The A1 alive share is still computed and published next to it, with a per launchpad reserve
  diagnostic (median reserve and share of zero or missing).
- Chain check (scripts/07_validate_reserve.py, random sample of 12 pools per launchpad created in the last 24 hours,
  public RPC, read-only): for pump-fun the reserve reported by CoinGecko (about 1,380 USD on fresh curves) equals the
  virtual reserve of the bonding curve (30 virtual SOL) while the real SOL held is zero to a few dollars. For pumpswap
  the reported reserve disagrees with the SOL balance of the pool quote vault in both directions (for example 0.002
  USD reported against about 70,000 USD held, and 1,412 USD reported against about 160 USD held). The sample is
  small and descriptive. Consequence: the A1 alive share is reported only as a diagnostic, the active measure is
  the primary measure for comparing launchpads, and neither is claimed to measure economic survival of a token.

### Amendment A3 (2026-12-08 UTC, post hoc, written after day-1 and day-3 results had been seen)

Trigger: an independent review of the code against this README. Everything is in config.yaml under study_a3 and
validation; no measure defined above was changed.

- The registered cohort rule (pools first seen within 60 minutes of creation) had not been applied by the A1
  analysis. It is now applied, and the number of tokens excluded for late capture is published.
- Graduation venues (pumpswap, meteora-damm-v2, raydium pools and similar, list in config.yaml) are reported in a
  separate block. Many of their tokens started on a launchpad before the collector saw them, so they are not a
  launchpad population and are not compared with launchpads.
- Launchpad groups are fixed once from the whole cohort. Before, groups were recomputed per checkpoint, so a
  launchpad could move in and out of the other group between checkpoints.
- Intervals: a cluster bootstrap by launch hour, the interval A1 promised. The Wilson interval, which treats
  tokens as independent, is kept in the JSON as a naive reference.
- Chain check: 50 pools per launchpad; for pumpswap the mints are read first to find which side holds wrapped SOL
  (either can, on chain), both vaults are read, and the reported reserve is compared with the two-sided value. The
  earlier check compared a two-sided figure with one vault and ignored orientation, so the pumpswap disagreement
  reported under A2 was at least partly an error of the check, not of the index. Current ratios are on the page. Results are published
  as ratios with flags and RPC error counts. For pump-fun the earlier sample showed the reported reserve at about 0.8
  times the virtual reserve, not equal to it.
- Consequence: every published figure changes, including those shown before this amendment.
