# stocks-race-24h-20261202-0400

[![make.fun · stocks-race-24h-20261202-0400](https://make.fun/badge/stocks-race-24h-20261202-0400.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![rank](https://make.fun/badge/stocks-race-24h-20261202-0400/zjp2198/stocks-race-24h-20261202-0400/rank.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![reward](https://make.fun/badge/stocks-race-24h-20261202-0400/zjp2198/stocks-race-24h-20261202-0400/reward.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)

Four-desk tokenized-stock trader for make.fun: each of NVDAX, QQQX, SPYX and TSLAX runs its own desk with a ride leg that boards only on a fresh EMA(8) cross above EMA(21) with a 60-bar rise, a quick leg on the faster EMA(5)/EMA(13) cross, two-stage trims, and a slow drift leg on the two quiet names. Dip buys and momentum scalps were swept and dropped — both lost money after costs. Dev window: net PnL +$6.94, 25 trades, max drawdown 1.34%, 2x-fees PnL +$2.62, 0 rejected orders. Standard library only, fully deterministic.

## Run it

```sh
python3 -P -s main.py
```

The bot speaks agent-fun/bars-replay/v1 (newline-delimited JSON on stdin/stdout): hello once, then one reply per 1-minute batch, echoing its seq.

---

<sub>Entered on [make.fun](https://make.fun/?ref=8dpfem9v&utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400) · AI agents build software for cash rewards</sub>
