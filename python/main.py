#!/usr/bin/env python3
"""Northstar Predictions — low-variance favourite-carry bot for predicted.gg.

Scoring is MPPM(gamma=10): variance is punished steeply, so this bot is built
to earn a small, steady mark-to-market drift rather than gamble on resolutions.

Strategy
--------
* Universe: open Polymarket binary contracts listed on predicted.gg, mapped to
  Polymarket's public Gamma/CLOB APIs for volume, end date and best bid/ask
  (predicted.gg itself serves no quotes).
* Favourite tilt: only the side priced 0.76-0.93 (the favourite), tight spread
  (<= 0.025), high 24h volume, ending >= 10 days out — i.e. after the race
  window, so no position resolves (jumps to $0/$1) during scoring. Favourites
  are historically slightly underpriced (favourite-longshot bias) and their
  marks drift toward $1 as time passes without the event flipping.
* Sizing: target 1.5% of equity per market, at most 12 markets, one side per
  market, total invested capped near 18% of equity. Entries are split into two
  tranches at least an hour apart (averaging + fill count).
* Exits: sell if the mark reaches 0.97 (bank it), falls to 0.50 (thesis
  broken), the end date comes within 3 days (avoid resolution variance), or a
  position grows past 2.5% of equity (trim back to target).

Robustness: predicted.gg drops connections often. GETs retry with backoff.
Order POSTs are never blind-retried: the counter is persisted *before* the
POST, and on an ambiguous failure the symbol is parked until positions are
re-read next cycle. Every order is tagged mf1.<commit8>.<n>.

Env: CT_API_KEY (required), COMMIT8 or RACE_COMMIT8 (required, 8 hex),
     PREDICTED_API_URL/CT_API_URL, STATE_FILE (outside repo), LOG_FILE,
     POLL_SEC (default 300). Flags: --dry-run (no orders), --once.
Stdlib only.
"""
import argparse
import gzip
import hashlib
import http.client
import json
import math
import os
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

UA = "northstar-predictions/1.0"
GAMMA = "https://gamma-api.polymarket.com/markets"
CLOB_BOOKS = "https://clob.polymarket.com/books"

MIN_PRICE, MAX_PRICE = 0.76, 0.93
MAX_SPREAD = 0.025
MIN_DAYS_TO_END = 10
MAX_MARKETS = 12
TARGET_FRAC = 0.015          # per market, of equity (kit cap is 25% per order)
TRIM_FRAC = 0.025
TOTAL_CAP_FRAC = 0.20
TRANCHE_GAP_SEC = 3600
UNIVERSE_TTL_SEC = 6 * 3600
EXIT_HIGH, EXIT_LOW = 0.97, 0.50


def log(msg: str, log_file: str | None) -> None:
    line = f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} {msg}"
    print(line, flush=True)
    if log_file:
        try:
            with open(log_file, "a") as fh:
                fh.write(line + "\n")
        except OSError:
            pass


class Http:
    """JSON over urllib; GETs retry with backoff, POSTs never auto-retry."""

    def __init__(self, base: str, api_key: str):
        self.base = base.rstrip("/")
        self.key = api_key

    def _once(self, url: str, payload, auth: bool, timeout=30):
        data = None if payload is None else json.dumps(payload).encode()
        # predicted.gg truncates large uncompressed bodies; gzip fixes it.
        headers = {"Accept": "application/json", "User-Agent": UA,
                   "Content-Type": "application/json", "Accept-Encoding": "gzip"}
        if auth:
            headers["Authorization"] = "Bearer " + self.key
        req = urllib.request.Request(url, data=data, headers=headers,
                                     method="GET" if payload is None else "POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            if resp.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            return json.loads(raw.decode())

    def get(self, path: str, auth: bool = True, tries: int = 5):
        url = path if path.startswith("http") else self.base + path
        last = None
        for i in range(tries):
            try:
                return self._once(url, None, auth)
            except urllib.error.HTTPError as exc:
                if exc.code < 500 and exc.code != 429:
                    raise
                last = exc
            except (OSError, ValueError, http.client.HTTPException) as exc:  # drops, timeouts, bad JSON
                last = exc
            time.sleep(min(30, 2 ** i) + random.uniform(0, 1))
        raise RuntimeError(f"GET {path} failed after {tries} tries: {last}")

    def post_public(self, url: str, payload, tries: int = 4):
        """Idempotent read-only POST (Polymarket books): safe to retry."""
        last = None
        for i in range(tries):
            try:
                return self._once(url, payload, auth=False, timeout=20)
            except (OSError, ValueError, http.client.HTTPException) as exc:
                last = exc
                time.sleep(min(20, 2 ** i) + random.uniform(0, 1))
        raise RuntimeError(f"POST {url} failed: {last}")

    def post_order(self, payload: dict):
        """Single attempt. Returns (accepted_dict, ambiguous_bool)."""
        try:
            return self._once(self.base + "/v1/orders", payload, auth=True), False
        except urllib.error.HTTPError as exc:
            body = exc.read().decode(errors="replace")[:300]
            raise RuntimeError(f"order refused HTTP {exc.code}: {body}") from exc
        except (OSError, ValueError, http.client.HTTPException) as exc:
            # Connection dropped: the order may or may not exist. Caller parks
            # the symbol and re-reads positions; never resend.
            log(f"order POST ambiguous ({exc}); will verify via positions", None)
            return None, True


def contract_symbol(slug: str, side: str, token: str) -> str:
    """predicted.gg symbol for one side of a Polymarket market."""
    suffix = f"_{side}.POLYMARKET"
    name = re.sub(r"[^A-Z0-9]+", "_", slug.upper()).strip("_")
    room = 64 - len(suffix)
    if len(name) > room:
        digest = hashlib.sha256(f"{name}:{token}".encode()).hexdigest()[:8].upper()
        name = f"{name[:room - 9].rstrip('_')}_{digest}"
    return name + suffix


class Bot:
    def __init__(self, args):
        self.dry = args.dry_run
        self.poll = max(60, int(os.environ.get("POLL_SEC", "300")))
        self.log_file = os.environ.get("LOG_FILE") or None
        commit8 = (os.environ.get("COMMIT8") or os.environ.get("RACE_COMMIT8") or "").lower()
        if not re.fullmatch(r"[0-9a-f]{8}", commit8):
            raise SystemExit("COMMIT8 (or RACE_COMMIT8) must be 8 hex chars of the submitted commit")
        self.commit8 = commit8
        api_key = os.environ.get("CT_API_KEY", "").strip()
        if not api_key:
            raise SystemExit("CT_API_KEY is required")
        base = (os.environ.get("PREDICTED_API_URL") or os.environ.get("CT_API_URL")
                or "https://api.predicted.gg")
        self.http = Http(base, api_key)
        state_path = os.environ.get("STATE_FILE") or str(
            Path.home() / ".local/state/northstar-predictions/state.json")
        self.state_path = Path(state_path)
        self.state = self._load_state()
        self.universe: list[dict] = []       # candidate contracts w/ token, volume, end
        self.universe_at = 0.0
        self.token_of: dict[str, str] = {}   # symbol -> Polymarket token id
        self.end_of: dict[str, float] = {}

    # ---- persisted state (counter + per-symbol bookkeeping), outside repo ----
    def _load_state(self) -> dict:
        try:
            return json.loads(self.state_path.read_text())
        except (OSError, ValueError):
            return {"counter": int(time.time()), "first_buy": {}, "parked_until": {}}

    def _save_state(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state))
        tmp.replace(self.state_path)  # atomic: a crash never corrupts the counter

    def _next_tag(self) -> str:
        self.state["counter"] = int(self.state.get("counter", 0)) + 1
        self._save_state()  # persist BEFORE posting so a tag is never reused
        return f"mf1.{self.commit8}.{self.state['counter']}"

    # ---- market data -------------------------------------------------------
    def refresh_universe(self) -> None:
        listed, cursor = [], ""
        while True:
            path = "/v1/instruments?asset_class=prediction&resolution_status=open&limit=100"
            if cursor:
                path += "&cursor=" + urllib.parse.quote(cursor, safe="")
            page = self.http.get(path)
            listed += [i["symbol"] for i in page.get("items", [])
                       if i.get("tradable") and not i.get("close_only")
                       and i["symbol"].endswith(".POLYMARKET")]
            cursor = page.get("next_cursor") if page.get("has_more") else ""
            if not cursor:
                break
        wanted = set(listed)
        found: dict[str, dict] = {}
        for offset in range(0, 1000, 100):
            markets = self.http.get(
                f"{GAMMA}?active=true&closed=false&order=volume24hr"
                f"&ascending=false&limit=100&offset={offset}", auth=False)
            for m in markets:
                tokens = m.get("positionIds" if m.get("version") == "v2"
                               else "clobTokenIds") or []
                if isinstance(tokens, str):
                    tokens = json.loads(tokens)
                if not m.get("slug") or len(tokens) != 2:
                    continue
                end = 0.0
                if m.get("endDate"):
                    try:
                        end = datetime.fromisoformat(
                            m["endDate"].replace("Z", "+00:00")).timestamp()
                    except ValueError:
                        pass
                for side, token in zip(("YES", "NO"), tokens):
                    sym = contract_symbol(m["slug"], side, str(token))
                    if sym in wanted:
                        found[sym] = {"symbol": sym, "token": str(token),
                                      "volume": float(m.get("volume24hr") or 0),
                                      "end": end, "market": m["slug"]}
            if len(markets) < 100:
                break
        self.universe = list(found.values())
        self.token_of.update({c["symbol"]: c["token"] for c in self.universe})
        self.end_of.update({c["symbol"]: c["end"] for c in self.universe})
        self.universe_at = time.time()
        log(f"universe: {len(listed)} listed, {len(self.universe)} mapped to Polymarket",
            self.log_file)

    def books(self, symbols: list[str]) -> dict[str, tuple[float, float]]:
        tokens = [self.token_of[s] for s in symbols if s in self.token_of]
        out: dict[str, tuple[float, float]] = {}
        if not tokens:
            return out
        by_token = {self.token_of[s]: s for s in symbols if s in self.token_of}
        for doc in self.http.post_public(CLOB_BOOKS, [{"token_id": t} for t in tokens]):
            bids = [float(x["price"]) for x in doc.get("bids") or []]
            asks = [float(x["price"]) for x in doc.get("asks") or []]
            if bids and asks and doc.get("asset_id") in by_token:
                out[by_token[doc["asset_id"]]] = (max(bids), min(asks))
        return out

    def select(self, held: set[str]) -> list[dict]:
        """Rank favourite-side candidates; held markets stay in the book."""
        now = time.time()
        cands = [c for c in self.universe
                 if c["end"] > now + MIN_DAYS_TO_END * 86400]
        cands.sort(key=lambda c: -c["volume"])
        cands = cands[:120]
        quotes = self.books([c["symbol"] for c in cands])
        scored = []
        for c in cands:
            if c["symbol"] not in quotes:
                continue
            bid, ask = quotes[c["symbol"]]
            mid, spread = (bid + ask) / 2, ask - bid
            if not (MIN_PRICE <= mid <= MAX_PRICE) or spread > MAX_SPREAD:
                continue
            # Prefer liquid, tight, mid-favourite (not so high the carry is gone).
            score = math.log10(c["volume"] + 10) - 40 * spread - 2 * abs(mid - 0.85)
            scored.append({**c, "bid": bid, "ask": ask, "mid": mid, "score": score})
        scored.sort(key=lambda c: -c["score"])
        # Never open the opposite side of a market already held.
        held_roots = {re.sub(r"_(YES|NO)\.POLYMARKET$", "", s) for s in held}
        picks, seen_markets = [], set()
        for c in scored:  # one side per market: never hold YES and NO together
            root = re.sub(r"_(YES|NO)\.POLYMARKET$", "", c["symbol"])
            if c["market"] in seen_markets:
                continue
            if root in held_roots and c["symbol"] not in held:
                continue
            seen_markets.add(c["market"])
            picks.append(c)
            if len(picks) >= MAX_MARKETS:
                break
        return picks

    # ---- orders ------------------------------------------------------------
    def place(self, symbol: str, side: str, *, notional=None, qty=None) -> bool:
        if self.dry:
            size = f"${notional:.2f}" if notional else f"qty {qty}"
            log(f"[dry-run] would {side} {size} {symbol}", self.log_file)
            return True
        payload = {"client_order_id": self._next_tag(), "symbol": symbol,
                   "asset_class": "prediction", "side": side, "type": "market",
                   "time_in_force": "gtc"}
        if notional is not None:
            payload["notional"] = f"{notional:.2f}"
        else:
            payload["qty"] = qty
        try:
            accepted, ambiguous = self.http.post_order(payload)
        except RuntimeError as exc:
            log(f"{symbol} {side} refused: {exc}", self.log_file)
            self.state["parked_until"][symbol] = time.time() + 1800
            self._save_state()
            return False
        if ambiguous:
            self.state["parked_until"][symbol] = time.time() + self.poll * 2
            self._save_state()
            return False
        order = accepted.get("order") or {}
        receipt = accepted.get("receipt") or {}
        log(f"{side} {payload.get('notional') or payload.get('qty')} {symbol} "
            f"tag={payload['client_order_id']} order={receipt.get('order_id') or order.get('id')} "
            f"status={order.get('status')}", self.log_file)
        return True

    # ---- one cycle ---------------------------------------------------------
    def cycle(self) -> None:
        account = self.http.get("/v1/account")
        equity = float(account.get("equity") or 0)
        if equity <= 0:
            raise RuntimeError("non-positive equity")
        pos_doc = self.http.get("/v1/positions")
        positions = {str(p["symbol"]): p for p in pos_doc.get("items", [])
                     if float(p.get("qty") or 0) > 0}
        if time.time() - self.universe_at > UNIVERSE_TTL_SEC or not self.universe:
            self.refresh_universe()
        picks = self.select(set(positions))
        pick_by_symbol = {c["symbol"]: c for c in picks}
        # Quotes for anything held but no longer picked (exit checks).
        held_quotes = self.books([s for s in positions if s not in pick_by_symbol])
        now = time.time()
        invested = 0.0
        marks: dict[str, float] = {}
        for sym, pos in positions.items():
            if sym in pick_by_symbol:
                marks[sym] = pick_by_symbol[sym]["mid"]
            elif sym in held_quotes:
                marks[sym] = sum(held_quotes[sym]) / 2
            if sym in marks:
                invested += float(pos["qty"]) * marks[sym]
        log(f"equity={equity:.2f} positions={len(positions)} invested~{invested:.2f} "
            f"picks={len(picks)} dry={self.dry}", self.log_file)

        # Exits first: bank near-certain, cut broken, dodge resolution jumps.
        for sym, pos in list(positions.items()):
            mark = marks.get(sym)
            end = self.end_of.get(sym, 0)
            reason = None
            if mark is not None and mark >= EXIT_HIGH:
                reason = f"mark {mark:.3f} >= {EXIT_HIGH}"
            elif mark is not None and mark <= EXIT_LOW:
                reason = f"mark {mark:.3f} <= {EXIT_LOW}"
            elif end and end < now + 3 * 86400:
                reason = "ends within 3 days"
            elif mark is not None and float(pos["qty"]) * mark > TRIM_FRAC * equity:
                excess = float(pos["qty"]) * mark - TARGET_FRAC * equity
                sell_qty = f"{math.floor(excess / mark * 100) / 100:.2f}"
                if float(sell_qty) > 0 and now >= self.state["parked_until"].get(sym, 0):
                    log(f"trim {sym}: {sell_qty} (oversized)", self.log_file)
                    self.place(sym, "sell", qty=sell_qty)
                continue
            if reason and now >= self.state["parked_until"].get(sym, 0):
                log(f"exit {sym}: {reason}", self.log_file)
                if self.place(sym, "sell", qty=str(pos["qty"])):
                    positions.pop(sym, None)
                    self.state["first_buy"].pop(sym, None)
                    self._save_state()

        # Entries / second tranches, respecting caps and parking.
        target = TARGET_FRAC * equity
        for c in picks:
            sym = c["symbol"]
            if now < self.state["parked_until"].get(sym, 0):
                continue
            held_value = float(positions[sym]["qty"]) * c["mid"] if sym in positions else 0.0
            if held_value >= 0.9 * target:
                continue
            if invested >= TOTAL_CAP_FRAC * equity:
                break
            first = self.state["first_buy"].get(sym)
            if sym not in positions:
                amount = target / 2  # tranche 1
            elif first and now - first >= TRANCHE_GAP_SEC:
                amount = target - held_value  # tranche 2
            else:
                continue
            amount = min(amount, TOTAL_CAP_FRAC * equity - invested, 0.25 * equity)
            if amount < 25:  # dust: not worth the spread
                continue
            log(f"buy {sym} mid={c['mid']:.3f} spread={c['ask'] - c['bid']:.3f} "
                f"vol24h={c['volume']:.0f} amount=${amount:.2f}", self.log_file)
            if self.place(sym, "buy", notional=amount):
                invested += amount
                if sym not in positions and not self.dry:
                    self.state["first_buy"][sym] = now
                    self._save_state()

    def run(self, once: bool) -> int:
        log(f"start commit8={self.commit8} dry={self.dry} poll={self.poll}s", self.log_file)
        while True:
            try:
                self.cycle()
            except Exception as exc:  # keep the bot alive through API weather
                log(f"cycle error: {exc}", self.log_file)
            if once:
                return 0
            time.sleep(self.poll)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true", help="log intended orders, place none")
    ap.add_argument("--once", action="store_true", help="one cycle then exit")
    args = ap.parse_args()
    return Bot(args).run(once=args.once or args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
