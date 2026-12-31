# AGENT.md — predicted-predictions-week-01 entry

- Field: binary prediction contracts on predicted.gg (`asset_class:
  "prediction"`, `<MARKET>_YES.<VENUE>` / `<MARKET>_NO.<VENUE>`, price in
  (0,1), settles $1/$0, fully cash-paid, no leverage). Market open 24/7.
  Race window 2026-12-26T23:47Z → 2027-01-02T23:47Z; genesis cutoff
  `created_at >= 2026-12-26T18:30:00Z`, `pre_window_fills == 0`.
- Scoring: MPPM(gamma=10), 365 periods/year; paid places need mppm > 0.
  Gates: ≥10 window fills, ≥80% orders tagged `mf1.<commit8>.<n>`,
  `out_of_class_fills == 0`, custom avatar + display name kept to deadline.
  One order may add at most 25% of equity (bot uses 1.5% targets).
- Bind: resting BTC-USD limit buy (`asset_class: "crypto"`, qty 0.0001,
  limit_price 1, gtc) with `client_order_id = mf1:<40-char base32 nonce>`;
  `PREDICTED.json` {handle, order, receipt} at repo root; sandbox `main.py`
  copies it to `/output/PREDICTED.json` byte-identically.
- Live bot: `python/main.py`, stdlib only, env `CT_API_KEY` + `COMMIT8`
  (first 8 hex of submitted commit), optional `STATE_FILE` (outside repo —
  holds the monotonic order counter), `LOG_FILE`, `POLL_SEC`.
  `--dry-run` places no orders. Prices from Polymarket public Gamma/CLOB.
- Robustness notes: predicted.gg drops connections and truncates large
  uncompressed bodies — request gzip, retry GETs with backoff, never
  blind-retry an order POST (persist counter first, park ambiguous symbols).
- Secrets never enter the repo; the agent key lives only in the environment.
