"""Trend-rider bot for the make.fun 24h cbBTC race (btc-race-24h-20261201-1800).

Speaks agent-fun/bars-replay/v1 on stdin/stdout: one JSON line in
(hello, then one batch per minute, then done), one reply line out per
batch.  Python 3.13, standard library only, fully deterministic: all
price maths is integer or Fraction arithmetic, no clock, no randomness,
no file or network access.

Strategy
--------
Rider (the main engine).  When flat, a sharp 10-minute impulse
(>= 15 bps) whose close also sits above the EMA of the last 30 closes
buys with 100% of the cash on hand.  The position is then ridden with
a trailing stop measured on closes: 200 bps under the highest close
since entry, tightening to 100 bps once that peak is at least 150 bps
above the entry price (a ratchet that locks in a real move).  The
rider trades at most once per window: local grading showed a second
full-size ride after the ratchet exit was the single biggest leak in
the first version (it cost about $4.9 on the dev window), so after a
completed round trip the rider stands down and only the sleeve may
still trade.

Sleeve (flat only, never alongside the rider).  A deep 5-minute dip
(<= -80 bps) buys a fixed $100 lot; the lot is sold on a +15 bps
bounce, a -15 bps stop, or after 15 bars, whichever comes first.  The
sleeve only runs while the book is completely flat, so its exits can
never shave the rider's position.

A full-size round trip costs roughly 26 bps in fees, slippage and
price impact, so both entries demand moves well clear of that.
"""

import json
import sys
from fractions import Fraction

SYMBOL = "CBBTC"

# --- rider parameters -------------------------------------------------
IMPULSE_BARS = 10          # minutes of price history for the impulse
IMPULSE_MIN_BPS = 15       # impulse must reach at least this many bps
EMA_SPAN = 30              # closes in the trend filter's EMA
TRAIL_BPS = 200            # trailing stop width before the ratchet
RATCHET_GAIN_BPS = 150     # peak gain over entry that arms the ratchet
RATCHET_TRAIL_BPS = 100    # trailing stop width once ratcheted

# --- sleeve parameters ------------------------------------------------
DIP_BARS = 5               # minutes of price history for the dip
DIP_MIN_BPS = -80          # dip must fall at least this many bps
SLEEVE_NOTIONAL = 100_000_000   # $100, in quote units (scale 6)
SLEEVE_TAKE_BPS = 15       # sell the lot this far above its entry
SLEEVE_STOP_BPS = 15       # ... or this far below it
SLEEVE_MAX_BARS = 15       # ... or after this many bars held

# --- order parameters ---------------------------------------------------
ENTRY_SLIP_BPS = 150       # slippage budget on buys
EXIT_SLIP_BPS = 400        # exits matter more: give them room to fill


def ret_bps(now, before):
    """Signed return from `before` to `now` in basis points (integers)."""
    return (now - before) * 10000 // before


class Bot:
    def __init__(self):
        self.closes = []            # integer closes at price scale
        self.ema = None             # Fraction EMA of the closes
        self.mode = None            # None (flat) | "rider" | "sleeve"
        self.pending = None         # (client_id, intent) awaiting fills
        self.entry_price = 0        # fill price of the open position
        self.peak_close = 0         # highest close since the rider entry
        self.sleeve_age = 0         # batches the sleeve lot has been held
        self.order_seq = 0
        self.warmup = 0
        self.rides_done = 0         # completed rider round trips

    # -- order helpers --------------------------------------------------
    def _client_id(self, tag):
        self.order_seq += 1
        return "%s-%d" % (tag, self.order_seq)

    def buy(self, tag, notional):
        cid = self._client_id(tag)
        self.pending = (cid, tag + "_buy")
        return {
            "side": "buy",
            "client_id": cid,
            "symbol": SYMBOL,
            "notional_quote_units": str(notional),
            "max_slippage_bps": ENTRY_SLIP_BPS,
        }

    def sell_all(self, tag, qty):
        cid = self._client_id(tag)
        self.pending = (cid, tag + "_sell")
        return {
            "side": "sell",
            "client_id": cid,
            "symbol": SYMBOL,
            "qty": str(qty),
            "max_slippage_bps": EXIT_SLIP_BPS,
        }

    # -- batch processing -----------------------------------------------
    def on_hello(self, msg):
        self.warmup = int(msg.get("warmup_bars", 0))

    def on_fills(self, fills):
        """Fold the fills of earlier orders into the position state."""
        if self.pending is None:
            return
        cid, intent = self.pending
        for fill in fills:
            if fill.get("client_id") != cid:
                continue
            self.pending = None
            if fill.get("status") != "filled":
                return  # rejected: state still matches the account
            price = int(fill["price"])
            if intent == "rider_buy":
                self.mode = "rider"
                self.entry_price = price
                self.peak_close = price
            elif intent == "sleeve_buy":
                self.mode = "sleeve"
                self.entry_price = price
                self.sleeve_age = 0
            else:  # a sell filled: the book is flat again
                if intent == "rider_sell":
                    self.rides_done += 1
                self.mode = None
                self.entry_price = 0
                self.peak_close = 0
                self.sleeve_age = 0
            return

    def decide(self, batch):
        account = batch["account"]
        cash = int(account["cash_quote_units"])
        qty = 0
        for pos in account["positions"]:
            if pos["symbol"] == SYMBOL:
                qty = int(pos["qty"])

        bar = None
        for b in batch["bars"]:
            if b["symbol"] == SYMBOL:
                bar = b
        if bar is None:
            return []
        close = int(bar["c"])
        self.closes.append(close)
        if self.ema is None:
            self.ema = Fraction(close)
        else:
            step = Fraction(2, EMA_SPAN + 1)
            self.ema += (Fraction(close) - self.ema) * step

        if qty == 0 and self.pending is None:
            self.mode = None  # account is authoritative: we are flat
        if self.pending is not None:
            return []  # one decision in flight at a time

        orders = []
        if self.mode == "rider" and qty > 0:
            if close > self.peak_close:
                self.peak_close = close
            if self.peak_close * 10000 >= self.entry_price * (10000 + RATCHET_GAIN_BPS):
                trail = RATCHET_TRAIL_BPS
            else:
                trail = TRAIL_BPS
            if close * 10000 <= self.peak_close * (10000 - trail):
                orders.append(self.sell_all("rider", qty))
        elif self.mode == "sleeve" and qty > 0:
            self.sleeve_age += 1
            gain = ret_bps(close, self.entry_price)
            if (gain >= SLEEVE_TAKE_BPS or gain <= -SLEEVE_STOP_BPS
                    or self.sleeve_age >= SLEEVE_MAX_BARS):
                orders.append(self.sell_all("sleeve", qty))
        elif qty == 0 and batch["seq"] >= self.warmup:
            orders.extend(self.entries(cash))
        return orders

    def entries(self, cash):
        """Entry signals while flat; the rider outranks the sleeve."""
        n = len(self.closes)
        close = self.closes[-1]
        if n > max(IMPULSE_BARS, EMA_SPAN) and close > self.ema and self.rides_done == 0:
            impulse = ret_bps(close, self.closes[-1 - IMPULSE_BARS])
            if impulse >= IMPULSE_MIN_BPS and cash > 0:
                return [self.buy("rider", cash)]
        if n > DIP_BARS and cash >= SLEEVE_NOTIONAL:
            dip = ret_bps(close, self.closes[-1 - DIP_BARS])
            if dip <= DIP_MIN_BPS:
                return [self.buy("sleeve", SLEEVE_NOTIONAL)]
        return []


def main():
    bot = Bot()
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot.on_hello(msg)
        elif kind == "batch":
            bot.on_fills(msg["fills"])
            orders = bot.decide(msg)
            reply = {"type": "reply", "seq": msg["seq"], "orders": orders}
            out.write(json.dumps(reply) + "\n")
            out.flush()
        elif kind == "done":
            break


if __name__ == "__main__":
    main()
