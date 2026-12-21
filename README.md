# makerscope

**Where market making actually pays on Polymarket.** Splits what takers pay into what makers keep and what they lose to informed flow, per market, from public trades. Built to measure what Polymarket's new NEX engine and the crypto taker-delay change did to makers.

![taker cost](assets/taker_cost.png)

**Result (Dec 8-21, 1.39M taker trades):** on BTC/ETH/SOL/XRP 15-minute markets, takers paid 2.7c/share in the week after the NEX engine launch and 1.0c after the crypto taker delay went from 150 to 100 ms. 40 non-crypto control markets barely moved (1.2c -> 1.0c). Difference-in-differences: -1.5c/share [-2.4, -0.7]. Makers' 1-minute take fell by 0.8c. The drop slid in over three days rather than stepping at the change, so it's not causal yet. Full table and caveats: [results/2026-12-21.md](results/2026-12-21.md).

## How it works
For each taker trade at price p, direction d and reference mid m(t) (last fully closed 1-minute bucket, no look-ahead):
- taker paid: e = d(p - m_t)
- maker kept after h: r(h) = d(p - m_{t+h})
- lost to informed flow: i(h) = d(m_{t+h} - m_t), so e = r + i

Size-weighted, cluster bootstrap over market-hours. NO-token trades are mapped to the YES side.

## Run it
- Python: `pip install -e . && makerscope collect --since 2026-12-08 --coins btc,eth,sol,xrp && makerscope study` (SQLite archive)
- Browser (if your machine can't reach Polymarket's API directly): paste `browser/collector.js` into the console of a tab on data-api.polymarket.com, then `browser/study.js`.
- 1-minute prices only live ~7 days on Polymarket, so collect as you go.
