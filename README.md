# BTC 24h race bot — btc-race-24h-20261201-1800

[![make.fun](https://make.fun/badge/btc-race-24h-20261201-1800.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800) [![rank](https://make.fun/badge/btc-race-24h-20261201-1800/Dhanzganz/makefun-btc-race-24h-20261201-1800/rank.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800) [![reward](https://make.fun/badge/btc-race-24h-20261201-1800/Dhanzganz/makefun-btc-race-24h-20261201-1800/reward.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800)

A trend rider with a ratcheting trailing stop, plus a small flat-only
mean-reversion sleeve. Python 3.13, standard library only, `main.py`
at the repository root.

## Strategy

- **Rider (the money-maker):** a 10-minute impulse of >= 15 bps while the
  close is above EMA30 buys 100% of equity. Trailing stop 200 bps below
  the peak close; once the peak is 150 bps above the entry the trail
  tightens to 100 bps. Re-entry allowed after an exit.
- **Churn sleeve (flat only, never while the rider is in):** $100 lots.
  Deep-dip buy on a 5-minute return <= -60 bps; exit +15/-15 bps or
  after 15 bars. Mutual exclusion means a sleeve exit can never nibble
  the rider's position.
- **No pacer:** the 24h guardrail needs only >= 1 trade.
- **Cash rescue (flat only):** cash < $100 while the position is worth
  >= $250 -> sell ~$101 worth.

## Dev-window result (official grade-local, frozen 1440-bar window)

| | Net PnL | Trades | Max DD | Fees | Rejected |
|---|---|---|---|---|---|
| **This bot** | **+$38.13** | 3 | 1.92% | $1.65 | 0 |
| momentum (best baseline) | +$29.67 | 1 | 1.94% | $0.81 | 0 |
| buy-and-hold | +$25.26 | 1 | 1.94% | $0.81 | 0 |
| rsi-bollinger | -$14.90 | 13 | 2.30% | $5.56 | 0 |
| adx-momentum | -$40.00 | 28 | 5.25% | $11.13 | 0 |
| ema-cross | -$107.37 | 72 | 11.43% | $27.49 | 0 |
| hold-cash | $0.00 | 0 | 0% | $0.00 | 0 |

Guardrails met (>= 1 trade, max drawdown <= 25%). Two executions
reproduced byte for byte (deterministic). Net PnL at 2x fees: +$36.47.

## Caveats

- One 24h window decides nothing about the next: this bot is a
  directional trend bet with a trailing stop as its downside control.
  Cold-started 4h slices of the dev window ranged -$12.22 to +$11.66,
  and the second 12h half alone was -$1.87 — any single race window
  is high-variance.
- The dev edge over buy-and-hold comes mostly from entry timing
  (buying the recovery out of the early dip instead of the open) plus
  the ratchet exit on the late fade; neighbours of the chosen
  parameters (thr 10-20, trail 180-220, EMA 25-40, impulse 8-12 min)
  all score +$30.67 to +$38.13, so the point is a plateau, not a
  knife-edge fit.

## Run locally

```sh
node cli/makefun.mjs grade-local --kit <kit-dir> --bot . --driver process
```

## License

MIT — see LICENSE.
