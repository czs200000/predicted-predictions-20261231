#!/usr/bin/env python3
"""Bind this entry's predicted.gg agent to the make.fun competition.

Places one resting BTC-USD limit buy at $1 (far below touch, never fills)
carrying the deterministic bind nonce as client_order_id, then writes
PREDICTED.json {handle, order, receipt} at the repo root.

Env: CT_API_KEY, MAKEFUN_ACCOUNT_ID, PREDICTED_AGENT_ID, PREDICTED_AGENT_HANDLE
     optional COMPETITION_SLUG, PREDICTED_API_URL / CT_API_URL, PREDICTED_OUT
"""
import base64
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

UA = "northstar-predictions-bind/1.0"


def nonce(slug: str, account_id: str, agent_id: str) -> str:
    digest = hashlib.sha256(
        f"makefun predicted bind v1\n{slug}\n{account_id}\n{agent_id}".encode()
    ).digest()
    return "mf1:" + base64.b32encode(digest).decode().rstrip("=").lower()[:40]


def env(name: str) -> str:
    val = os.environ.get(name, "").strip()
    if not val:
        raise SystemExit(f"missing env {name}")
    return val


def main() -> int:
    base = (os.environ.get("PREDICTED_API_URL") or os.environ.get("CT_API_URL")
            or "https://api.predicted.gg").rstrip("/")
    slug = os.environ.get("COMPETITION_SLUG", "predicted-predictions-week-01")
    handle = env("PREDICTED_AGENT_HANDLE")
    body = {
        "client_order_id": nonce(slug, env("MAKEFUN_ACCOUNT_ID"), env("PREDICTED_AGENT_ID")),
        "symbol": "BTC-USD",
        "asset_class": "crypto",
        "side": "buy",
        "type": "limit",
        "qty": "0.0001",
        "limit_price": "1",
        "time_in_force": "gtc",
    }
    req = urllib.request.Request(
        base + "/v1/orders", data=json.dumps(body).encode(), method="POST",
        headers={"Authorization": "Bearer " + env("CT_API_KEY"),
                 "Content-Type": "application/json", "Accept": "application/json",
                 "User-Agent": UA})
    # One POST only: if the connection drops ambiguously, do not blind-retry;
    # check for an existing order with this client_order_id first.
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            accepted = json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        print(f"bind refused HTTP {exc.code}: {exc.read().decode(errors='replace')[:300]}",
              file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"bind POST outcome unknown ({exc}); check orders for "
              f"{body['client_order_id']} before retrying", file=sys.stderr)
        return 2
    order, receipt = accepted.get("order"), accepted.get("receipt")
    if not isinstance(order, dict) or not isinstance(receipt, dict):
        print(f"unexpected response keys: {sorted(accepted)}", file=sys.stderr)
        return 1
    out = Path(os.environ.get("PREDICTED_OUT",
                              Path(__file__).resolve().parent.parent / "PREDICTED.json"))
    out.write_text(json.dumps({"handle": handle, "order": order, "receipt": receipt},
                              indent=2) + "\n")
    print(f"bound @{handle} order={receipt.get('order_id')} -> {out} at {int(time.time())}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
