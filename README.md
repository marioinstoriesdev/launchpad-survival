# Launchpad Survival

Entry for the Long Tail hackathon (CoinGecko API x Superteam), Analytics track.

## Question

Of the tokens launched on Solana, how many still have real liquidity after 7 and 30 days,
and does it depend on the launchpad that created them?

## Status

Work in progress. Probe 01 (data validity) comes first. The dashboard is built only if the
data supports a sound study.

## Design

1. Probe 01 checks whether the CoinGecko onchain index keeps pools that died long ago.
   If it does not, any retrospective survival study would be biased toward survivors.
2. If dead pools are retained, cohorts are built retrospectively by pool age.
3. If dead pools are pruned, the study switches to forward tracking: new pools are
   sampled when they appear and followed over time.
4. A live dashboard shows survival by launchpad, with sample sizes next to every number.

## Definitions (proposed, to be confirmed before the study run)

- Alive pool: reserve_in_usd at or above 1,000 USD at the measurement time.
- Healthy pool: reserve_in_usd at or above 10,000 USD.
- Horizons: 7 and 30 days after pool creation.
- Launchpad: the dex id reported for the pool.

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
    cp .env.example .env        # then put your CoinGecko API key in .env
    python3 scripts/01_data_validity_probe.py --dry-run
    python3 scripts/01_data_validity_probe.py

The API key is read from the environment variable named in config.yaml. Never commit .env.

## How CoinGecko API is used

The onchain pools megafilter endpoint (Analyst plan) provides Solana pools filtered by age,
with reserve, volume and dex id. Pool OHLCV and holder data are planned for the study.

## How Solana is used

All pools and tokens analyzed are Solana pools indexed from Solana DEXes and launchpads.

## Attribution

Market data provided by the CoinGecko API.
