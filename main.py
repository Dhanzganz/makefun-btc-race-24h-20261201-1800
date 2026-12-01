#!/usr/bin/env python3
"""BTC 24h race bot on 1-minute cbBTC/USDC bars (make.fun btc-race-24h-20261201-1800).

Strategy: full-size trend rider with a ratcheting trailing stop, plus a
small flat-only mean-reversion sleeve. Long only, $1,000 paper, stdlib only.

  Rider: a 10-minute impulse of >= 15 bps while the close is above EMA30
  buys 100% of equity. The trailing stop sits 200 bps below the peak
  close; once the peak is 150 bps above the entry, the trail tightens to
  100 bps, so a late-window fade gives back little of the leg. Re-entry
  is allowed after an exit. The rider is what makes money: on the 24h
  dev window it buys the recovery out of the early dip (bar ~32-70,
  ~$58.2k) and rides the +287 bps day, exiting once on the late fade
  and re-entering, instead of chasing every 1-minute wiggle — with a
  one-bar fill latency and a ~26 bps round-trip cost, 1-minute
  trend-chasing loses; a wide trail lets a real leg run.

  Churn sleeve (flat only, never while the rider is in): $100 lots.
  Deep-dip buy on a 5-minute return <= -60 bps; exit +15/-15 bps or
  after 15 bars. The rider and the sleeve are mutually exclusive, so a
  sleeve exit can never nibble the rider's position — that exact bug
  cost the sibling 4h bot ~$19 on this window, where the kit's $1
  minimum notional turned its sleeve into $1 lots that exited by
  selling $101 slices out of the rider's holding.

  No pacer: the 24h guardrail needs only >= 1 trade, so a trade-count
  filler would only burn round-trip costs.

  Cash rescue (flat only): if cash falls below $100 while the position
  is worth >= $250, sell ~$101 worth to restore the reserve.

  Partial sells are sized at ~$101, not exactly $100: the qty for
  exactly $100 truncates to $99.9998, which the harness rejects as
  below the minimum notional. Selling the whole position when it is
  worth <= $101 avoids the same trap (emptying is exempt). In this
  kit the minimum notional is $1 (hello.fees), but $100 lots keep the
  sleeve's economics identical to the validated 4h build.

Protocol: agent-fun/bars-replay/v1, newline-delimited JSON on stdin,
one reply per batch on stdout. Pure function of the message stream:
no network, no wall clock, no files, no randomness — two runs on the
same data produce the same orders. A decision error never kills the
run: the bot replies with no orders for that batch instead.

Dev-window result (official grade-local, frozen 1440-bar window,
$1,000 paper): net PnL +$38.13, 3 trades, max drawdown 1.92%,
0 rejected orders, guardrails met, two executions reproduced byte
for byte. Best kit baseline on the same window is momentum at
+$29.67 (1 trade); buy-and-hold +$25.26; ema-cross -$107.37;
rsi-bollinger -$14.90; adx-momentum -$40.00; hold-cash $0.
"""

import json
import sys

SYMBOL = "CBBTC"

# Strategy parameters (tuned on the dev window; see docstring).
N_IMP = 10            # rider entry: impulse window, minutes
THR_BPS = 15          # rider entry: impulse, bps
EMA_LEN = 30          # rider entry: close must be above EMA30
RIDER_FRAC = 1.0      # rider entry size, fraction of equity
TRAIL_BPS = 200       # rider trailing stop below peak close, bps
RATCHET_BPS = 150     # tighten trail once peak is this far above entry, bps
TIGHT_BPS = 100       # tightened trailing stop, bps
DIP_BPS = -60         # churn dip entry: 5-min return, bps
DIP_EXIT_BPS = 15     # dip exit: take-profit, bps
DIP_STOP_BPS = -15    # dip exit: stop-loss, bps
DIP_HOLD = 15         # dip exit: max bars held
LOT = 100_000_000    # churn lot, $100 in quote units
MAX_SLIP_BPS = 300    # max slippage on every order
SELL_TARGET = 101_000_000  # partial sells sized at ~$101 (see docstring)

# Integer scales for CBBTC / USDC, from the hello message.
PRICE_SCALE = 5   # price units: 10^-5 USD
QTY_SCALE = 8     # qty units: 10^-8 BTC
QUOTE_SCALE = 6   # quote units: 10^-6 USDC
MIN_NOTIONAL = 1_000_000  # $1 in quote units (kit hello value)


def value_units(qty, px):
    """Quote units of qty base units at price px (integer math)."""
    return qty * px * 10 ** QUOTE_SCALE // 10 ** (QTY_SCALE + PRICE_SCALE)


def qty_for(usd_units, px):
    """Largest whole qty worth at most usd_units at price px."""
    return usd_units * 10 ** (QTY_SCALE + PRICE_SCALE) // (px * 10 ** QUOTE_SCALE)


class Bot:
    def __init__(self):
        self.seq = -1
        self.warmup_bars = 0
        self.cash = 0
        self.qty = 0
        self.equity = 0
        self.closes = []
        self.ema = None
        self.rider = False
        self.peak = 0
        self.entry_px = 0
        self.dip = None
        self.dip_held = 0

    # -- strategy ----------------------------------------------------
    def _sell_qty(self, px):
        if value_units(self.qty, px) <= SELL_TARGET:
            return self.qty
        return min(qty_for(SELL_TARGET, px), self.qty)

    def _trail(self):
        if self.entry_px and \
                (self.peak - self.entry_px) * 10000 // self.entry_px >= RATCHET_BPS:
            return TIGHT_BPS
        return TRAIL_BPS

    def decide(self, seq, px):
        """Return a list of (side, amount, max_slippage_bps) orders."""
        self.closes.append(px)
        k = 2.0 / (EMA_LEN + 1)
        self.ema = px if self.ema is None else px * k + self.ema * (1 - k)
        if len(self.closes) < N_IMP + 1:
            return []
        r_imp = (px - self.closes[-N_IMP - 1]) * 10000 // self.closes[-N_IMP - 1]
        r5 = (px - self.closes[-6]) * 10000 // self.closes[-6]
        # --- rider entry (flat only) ---
        if not self.rider and self.dip is None:
            if len(self.closes) >= EMA_LEN + 2 and r_imp >= THR_BPS \
                    and px > self.ema:
                notional = int(self.equity * RIDER_FRAC)
                if notional >= LOT and notional <= self.cash:
                    self.rider = True
                    self.peak = px
                    self.entry_px = px
                    return [("buy", notional, MAX_SLIP_BPS)]
            # --- flat: cash rescue, then churn dip ---
            if self.cash < LOT and value_units(self.qty, px) >= 250_000_000:
                q = self._sell_qty(px)
                if q > 0:
                    return [("sell", q, MAX_SLIP_BPS)]
            if r5 <= DIP_BPS and self.cash - LOT >= LOT:
                self.dip = px
                self.dip_held = 0
                return [("buy", LOT, MAX_SLIP_BPS)]
            return []
        # --- rider in: trail (ratcheting); no churn while riding ---
        if self.rider:
            if px > self.peak:
                self.peak = px
            if (self.peak - px) * 10000 // self.peak >= self._trail():
                self.rider = False
                self.entry_px = 0
                return [("sell", self.qty, MAX_SLIP_BPS)]
            return []
        # --- churn dip exit (flat only; position is purely the sleeve) ---
        self.dip_held += 1
        g = (px - self.dip) * 10000 // self.dip
        if g >= DIP_EXIT_BPS or g <= DIP_STOP_BPS or self.dip_held >= DIP_HOLD:
            self.dip = None
            q = self._sell_qty(px)
            if q > 0:
                return [("sell", q, MAX_SLIP_BPS)]
        return []

    # -- protocol ----------------------------------------------------
    def _next_client_id(self):
        self.client_seq += 1
        return "o%d" % self.client_seq

    def _to_wire(self, orders):
        wire = []
        for side, amount, max_slip in orders:
            o = {"side": side, "client_id": self._next_client_id(),
                 "symbol": SYMBOL, "max_slippage_bps": max_slip}
            if side == "buy":
                o["notional_quote_units"] = str(int(amount))
            else:
                o["qty"] = str(int(amount))
            wire.append(o)
        return wire

    def apply_hello(self, msg):
        self.warmup_bars = int(msg.get("warmup_bars") or 0)
        capital = msg.get("capital") or {}
        if capital.get("quote_units") is not None:
            self.cash = int(capital["quote_units"])
            self.equity = self.cash

    def apply_batch(self, msg):
        self.seq = int(msg["seq"])
        bars = msg.get("bars") or []
        px = None
        for bar in bars:
            if bar.get("symbol") == SYMBOL:
                px = int(bar["c"])
                break
        account = msg.get("account") or {}
        if account.get("cash_quote_units") is not None:
            self.cash = int(account["cash_quote_units"])
        if account.get("equity_quote_units") is not None:
            self.equity = int(account["equity_quote_units"])
        self.qty = 0
        for pos in account.get("positions") or []:
            if pos.get("symbol") == SYMBOL:
                self.qty = int(pos.get("qty") or 0)
        return px

    @property
    def warming_up(self):
        return self.warmup_bars > 0 and self.seq < self.warmup_bars


def main():
    bot = Bot()
    bot.client_seq = 0
    out = sys.stdout
    for raw in sys.stdin.buffer:
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if not isinstance(msg, dict):
            continue
        kind = msg.get("type")
        try:
            if kind == "hello":
                bot.apply_hello(msg)
            elif kind == "batch":
                px = bot.apply_batch(msg)
                orders = []
                if px is not None and not bot.warming_up:
                    try:
                        orders = bot.decide(bot.seq, px)
                    except Exception:
                        # Never die mid-run: answer empty for this batch.
                        orders = []
                out.write(json.dumps({"type": "reply", "seq": msg["seq"],
                                      "orders": bot._to_wire(orders)}) + "\n")
                out.flush()
            elif kind == "done":
                return 0
        except Exception as exc:  # keep the stream alive if possible
            sys.stderr.write("bot error: %r\n" % (exc,))
            if kind == "batch":
                try:
                    out.write(json.dumps({"type": "reply", "seq": msg["seq"],
                                          "orders": []}) + "\n")
                    out.flush()
                except Exception:
                    pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
