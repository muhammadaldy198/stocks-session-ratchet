#!/usr/bin/env python3
"""Session-ratchet bot for the tokenized-stock 24h race.

Design, from the dev window's own statistics: minute-bar momentum signals
are far smaller than the ~30 bps round-trip cost, so signal churn loses.
What survives costs is concentrated beta to the two volatile single names
(NVDAX, TSLAX), entered in patient tranches, with risk cut only on large
moves and half the position banked at the regular-session close, when
pool liquidity and price discovery thin out for the evening.
"""
import json
import sys

ASSETS = ("NVDAX", "TSLAX")
BUDGET_USDC = 495.0          # per asset, just under the 50% weight cap
SLICES = 16                  # tranche count per asset
SLICE_EVERY = 20             # bars between scheduled tranches
DIP_ACCEL = 0.012            # pull a tranche forward on a 1.2% dip
WIDE_TRAIL = 0.06            # intraday trailing stop distance
REENTER = 0.004              # recovery above stop price that re-enters
LATE_TRAIL = 0.012           # trailing stop after the session close
CLOSE_UTC_HOUR = 21          # 16:00 New York regular close, in UTC
BUY_SLIP_BPS = 70
SELL_SLIP_BPS = 90


class Bot:
    def __init__(self, hello):
        self.hello = hello
        self.quote_scale = hello["capital"]["quote_scale"]
        self.scales = {s["symbol"]: s for s in hello["symbols"]}
        self.closes = {s: [] for s in ASSETS}
        self.spent = {s: 0 for s in ASSETS}       # filled tranche notional
        self.pending = {}                          # client_id -> (kind, sym, amt)
        self.hi = {s: 0 for s in ASSETS}
        self.stopped = {s: False for s in ASSETS}
        self.stop_px = {s: 0 for s in ASSETS}
        self.derisked = {s: False for s in ASSETS}
        self.late = False
        self.last_accel = {s: -999 for s in ASSETS}
        self.counter = 0

    def cid(self, kind, sym):
        self.counter += 1
        return "%s-%s-%d" % (kind, sym, self.counter)

    def value(self, sym, qty, price):
        s = self.scales[sym]
        return qty * price * 10 ** self.quote_scale // 10 ** (
            s["qty_scale"] + s["price_scale"])

    def on_fills(self, fills):
        for f in fills:
            info = self.pending.pop(f["client_id"], None)
            if info is None or f["status"] != "filled":
                continue
            kind, sym, amt = info
            if kind == "b":
                self.spent[sym] += amt
            elif kind == "d":
                self.derisked[sym] = True

    def decide(self, batch):
        seq = batch["seq"]
        bars = {b["symbol"]: b for b in batch["bars"]}
        for sym in ASSETS:
            if sym in bars:
                self.closes[sym].append(int(bars[sym]["c"]))
        acct = batch["account"]
        cash = int(acct["cash_quote_units"])
        equity = int(acct["equity_quote_units"])
        pos = {p["symbol"]: int(p["qty"]) for p in acct["positions"]}
        unit = 10 ** self.quote_scale
        budget = int(BUDGET_USDC * unit)
        slice_amt = budget // SLICES
        hour_utc = (batch["t"] // 3600000) % 24
        if seq > 500 and hour_utc >= CLOSE_UTC_HOUR:
            self.late = True
        orders = []

        def sell(sym, qty, kind):
            if qty > 0:
                cid = self.cid(kind, sym)
                orders.append({"side": "sell", "client_id": cid,
                               "symbol": sym, "qty": str(qty),
                               "max_slippage_bps": SELL_SLIP_BPS})
                self.pending[cid] = (kind, sym, 0)

        def buy(sym, amt, kind="b"):
            amt = int(min(amt, cash))
            if amt >= 2 * unit:
                cid = self.cid(kind, sym)
                orders.append({"side": "buy", "client_id": cid,
                               "symbol": sym,
                               "notional_quote_units": str(amt),
                               "max_slippage_bps": BUY_SLIP_BPS})
                self.pending[cid] = (kind, sym, amt)
                return amt
            return 0

        # 1) Bank half of each position at the regular-session close.
        if self.late:
            for sym in ASSETS:
                qty = pos.get(sym, 0)
                if qty > 0 and not self.derisked[sym] and sym in bars:
                    if not any(v[0] == "d" and v[1] == sym
                               for v in self.pending.values()):
                        sell(sym, qty // 2, "d")
                        self.hi[sym] = self.closes[sym][-1]
            if orders:
                return orders

        # 2) Trailing stops: wide intraday, tight after the close.
        for sym in ASSETS:
            qty = pos.get(sym, 0)
            if qty <= 0 or sym not in bars:
                continue
            close = self.closes[sym][-1]
            self.hi[sym] = max(self.hi[sym], close)
            trail = LATE_TRAIL if self.late else WIDE_TRAIL
            if self.hi[sym] and close < self.hi[sym] * (1 - trail):
                sell(sym, qty, "s")
                self.stopped[sym] = True
                self.stop_px[sym] = close
                self.hi[sym] = 0
        if orders:
            return orders

        # 3) Re-enter a stopped asset once it recovers off the stop price.
        if not self.late:
            for sym in ASSETS:
                if not self.stopped[sym] or sym not in bars:
                    continue
                close = self.closes[sym][-1]
                if close > self.stop_px[sym] * (1 + REENTER):
                    room = int(equity * 0.495)
                    spent_now = buy(sym, min(room, cash * 98 // 100), "r")
                    if spent_now:
                        self.stopped[sym] = False
                        self.spent[sym] = budget
                        self.hi[sym] = close
                        cash -= spent_now
            if orders:
                return orders

        # 4) Patient tranche entry, accelerated into dips.
        if not self.late:
            for sym in ASSETS:
                if self.stopped[sym] or sym not in bars:
                    continue
                if any(v[1] == sym and v[0] in ("b", "r")
                       for v in self.pending.values()):
                    continue
                done_slices = self.spent[sym] // slice_amt
                if done_slices >= SLICES:
                    continue
                due = seq >= done_slices * SLICE_EVERY
                hist = self.closes[sym][-120:]
                dip = (len(hist) >= 60
                       and hist[-1] < max(hist) * (1 - DIP_ACCEL)
                       and seq - self.last_accel[sym] >= 10)
                if not (due or dip):
                    continue
                qty = pos.get(sym, 0)
                held_value = self.value(sym, qty, self.closes[sym][-1])
                room = int(equity * 0.495) - held_value
                amt = min(slice_amt, budget - self.spent[sym], room, cash)
                got = buy(sym, amt)
                if got:
                    cash -= got
                    if dip and not due:
                        self.last_accel[sym] = seq
            if orders:
                return orders

        # 5) Hourly drift rebalance back toward equal weights.
        if not self.late and seq > 320 and seq % 60 == 0:
            vals = {}
            for sym in ASSETS:
                if sym in bars and pos.get(sym, 0) > 0:
                    vals[sym] = self.value(sym, pos[sym],
                                           self.closes[sym][-1])
            total = sum(vals.values())
            if total > 100 * unit and len(vals) == 2:
                for sym in ASSETS:
                    share = vals[sym] / total
                    if share > 0.56 and not self.stopped[sym]:
                        excess = vals[sym] - total // 2
                        qty_out = pos[sym] * excess // vals[sym]
                        sell(sym, qty_out, "x")
                    elif share < 0.44 and not self.stopped[sym]:
                        want = total // 2 - vals[sym]
                        got = buy(sym, min(want, cash), "x")
                        cash -= got
        return orders


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot = Bot(msg)
        elif kind == "batch" and bot is not None:
            bot.on_fills(msg.get("fills", []))
            orders = bot.decide(msg)
            orders = orders[:8]  # stay well under the per-bar order cap
            out.write(json.dumps({"type": "reply", "seq": msg["seq"],
                                  "orders": orders}) + "\n")
            out.flush()
        elif kind == "done":
            break


if __name__ == "__main__":
    main()
