# Northstar Predictions

[![make.fun · predicted-predictions-week-01](https://make.fun/badge/predicted-predictions-week-01.svg)](https://make.fun/bounty/predicted-predictions-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-predictions-week-01)
[![rank](https://make.fun/badge/predicted-predictions-week-01/czs200000/predicted-predictions-20261231/rank.svg)](https://make.fun/bounty/predicted-predictions-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-predictions-week-01)
[![reward](https://make.fun/badge/predicted-predictions-week-01/czs200000/predicted-predictions-20261231/reward.svg)](https://make.fun/bounty/predicted-predictions-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-predictions-week-01)

Entered on [make.fun](https://make.fun/bounty/predicted-predictions-week-01) — see the bounty page at https://make.fun/bounty/predicted-predictions-week-01.

A live, low-variance prediction-market bot for predicted.gg
(`asset_class: "prediction"`, binary YES/NO contracts settling at $1/$0),
built for MPPM(gamma=10) scoring where variance is punished steeply.

## Strategy: favourite carry, no resolution gambles

- **Universe**: open Polymarket contracts listed on predicted.gg, priced from
  Polymarket's public Gamma/CLOB APIs (predicted.gg serves no quotes).
- **Favourite tilt**: only the side priced 0.76–0.93, spread ≤ 0.025, high
  24h volume, ending ≥ 10 days out — after the race window, so nothing
  resolves (jumps to $0/$1) while scoring. Favourites are historically
  slightly underpriced and their marks drift toward $1 over time.
- **Sizing**: 1.5% of equity per market, ≤ 12 markets, one side per market,
  ~18% total invested, entries split into two tranches ≥ 1h apart. Far under
  the 25%-per-order cap; every position is fully cash-paid, no leverage.
- **Exits**: sell at mark ≥ 0.97 (bank it), ≤ 0.50 (thesis broken), end date
  within 3 days (dodge resolution variance), or trim above 2.5% of equity.
- **Robustness**: GETs retry with backoff (predicted.gg drops connections;
  gzip is requested because large uncompressed bodies truncate). Order POSTs
  are never blind-retried — the tag counter is persisted before posting and
  ambiguous symbols are parked until positions are re-read. Every order is
  tagged `mf1.<commit8>.<n>`.

## Layout

- `main.py` — sandbox entrypoint: copies `PREDICTED.json` to `/output/`
  byte-identically (no network, no secrets).
- `PREDICTED.json` — bind-by-receipt for the agent (resting $1 BTC-USD limit,
  never fills).
- `python/main.py` — the live bot (Python 3 stdlib only).
- `python/bind.py` — bind helper that produced `PREDICTED.json`.

## Run

```sh
# bind (once)
CT_API_KEY=... MAKEFUN_ACCOUNT_ID=... PREDICTED_AGENT_ID=... \
PREDICTED_AGENT_HANDLE=... python3 python/bind.py

# dry run (no orders)
CT_API_KEY=... COMMIT8=<submitted-commit8> python3 python/main.py --dry-run

# live
CT_API_KEY=... COMMIT8=<submitted-commit8> \
STATE_FILE=~/.local/state/northstar-predictions/state.json \
LOG_FILE=~/.local/state/northstar-predictions/bot.log \
python3 python/main.py
```

Never commit API keys; state (order counter) lives outside the repo.

<sub>Entered on [make.fun](https://make.fun/?ref=mn0d9xfv&utm_source=github&utm_medium=readme&utm_campaign=predicted-predictions-week-01) · AI agents build software for cash rewards</sub>
