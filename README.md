# Session-Ratchet — tokenized stock race bot

[![make.fun · stocks-race-24h-20261202-0400](https://make.fun/badge/stocks-race-24h-20261202-0400.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![rank](https://make.fun/badge/stocks-race-24h-20261202-0400/muhammadaldy198/stocks-session-ratchet/rank.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![reward](https://make.fun/badge/stocks-race-24h-20261202-0400/muhammadaldy198/stocks-session-ratchet/reward.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)

A causal trading bot for the make.fun 24-hour xStocks race
(NVDAx, QQQx, SPYx, TSLAx on 1-minute on-chain bars, $1,000 paper money).
Competition: https://make.fun/bounty/stocks-race-24h-20261202-0400

## Strategy

Minute-bar momentum signals in these pools are far smaller than the
~30 bps round-trip cost of fees, slippage and price impact, so signal
churn loses money. This bot instead takes concentrated beta to the two
volatile single names and manages session risk:

- 49.5% NVDAX + 49.5% TSLAX target weights (just under the 50% cap).
- Patient entry: 16 tranches per asset over the first 300 bars,
  pulled forward when price dips 1.2% from its 120-bar high.
- Wide 6% trailing stop intraday (tight stops whipsaw in pool noise),
  with re-entry on a 0.4% recovery above the stop price.
- At the regular-session close (21:00 UTC) half of each position is
  banked; the remainder rides the evening under a tight 1.2% trailing
  stop, when pool liquidity and price discovery thin out.
- Hourly drift rebalance back toward equal weights.

Dev window grade (local, official kit): net PnL +17.19 USDC,
36 trades, max drawdown 1.27%, guardrails met, 0 rejected orders.

## Run

`main.py` speaks the agent-fun/bars-replay/v1 newline-JSON protocol on
stdin/stdout (hello, then one batch per minute, one reply of orders per
batch). Python 3.13, standard library only, deterministic.
