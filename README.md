# BTC 24h race bot — btc-race-24h-20261201-1800

[![make.fun](https://make.fun/badge/btc-race-24h-20261201-1800.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800) [![rank](https://make.fun/badge/btc-race-24h-20261201-1800/Dhanzganz/makefun-btc-race-24h-20261201-1800/rank.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800) [![reward](https://make.fun/badge/btc-race-24h-20261201-1800/Dhanzganz/makefun-btc-race-24h-20261201-1800/reward.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800)

A one-ride trend bot with a ratcheting trailing stop, plus a small
flat-only dip sleeve. Python 3.13, standard library only, `main.py`
at the repository root. All price maths is integer/Fraction
arithmetic — no clock, no randomness — so two executions on the same
bars produce byte-identical orders.

## Strategy

- **Rider (one ride per window):** a 10-minute impulse of >= 15 bps
  whose close sits above the EMA of the last 30 closes buys with 100%
  of the cash on hand. The position is ridden with a trailing stop on
  closes: 200 bps under the highest close since entry, tightening to
  100 bps once that peak is >= 150 bps above the entry (the ratchet).
  After the round trip completes, the rider stands down for the rest
  of the window — in local grading a second full-size ride was the
  biggest single leak in the first version of this bot.
- **Sleeve (flat only, never alongside the rider):** a 5-minute dip
  of <= -80 bps buys a fixed $100 lot; the lot is sold on a +15 bps
  bounce, a -15 bps stop, or after 15 bars. Because it only runs
  while the book is empty, a sleeve exit can never shave the rider's
  position.

A full-size round trip costs roughly 26 bps in fees, slippage and
price impact, so both entries demand moves well clear of that.

## Dev-window result (official grade-local, frozen 1440-bar window)

| | Net PnL | Trades | Max DD | Fees | Rejected |
|---|---|---|---|---|---|
| **This bot** | **+$43.20** | 4 | 1.22% | $0.90 | 0 |
| momentum (best baseline) | +$29.67 | 1 | 1.94% | $0.81 | 0 |
| buy-and-hold | +$25.26 | 1 | 1.94% | $0.81 | 0 |
| rsi-bollinger | -$14.90 | 13 | 2.30% | $5.56 | 0 |
| adx-momentum | -$40.00 | 28 | 5.25% | $11.13 | 0 |
| ema-cross | -$107.37 | 72 | 11.43% | $27.49 | 0 |
| hold-cash | $0.00 | 0 | 0% | $0.00 | 0 |

Exact final grade: net PnL 43.196860 USDC, win rate 1.0, net PnL at
2x fees +$42.28. Guardrails met (>= 1 trade, max drawdown <= 25%).
Two separate grade-local runs produced identical action-log and
result hashes (deterministic).

## How it got here

The first version of this bot allowed the rider to re-enter after
its ratchet exit and scored +$38.13. Grading variants of it showed
the late re-entry cost about $4.9 on this window, so the revision
removed re-entry and deepened the sleeve's dip threshold from -60 to
-80 bps (fewer, deeper dislocations; better score at 2x fees too).
Every other parameter was swept against the official grader and the
original point (impulse 15 bps / 10 min, EMA 30, ratchet trail
100 bps armed at +150 bps) beat all of its neighbours.

## Caveats

- One 24h window decides nothing about the next: this is a
  directional trend bet whose downside control is the trailing stop.
  A race window that falls from the start gives the rider no entry
  and leaves only the small sleeve; a window that trends and then
  fades pays back up to the trail width from the peak before exit.

## Run locally

```sh
node cli/makefun.mjs grade-local --kit <kit-dir> --bot . --driver process
```

## License

MIT — see LICENSE.
