"""Maker economics from public trades: effective spread, realized spread, impact.

For a taker trade at price p with direction d (+1 = taker bought YES,
-1 = taker sold YES) and a reference mid m(t):

    effective half-spread   e    = d * (p - m(t))       what the taker paid
    realized spread at h    r(h) = d * (p - m(t + h))   what the maker kept
    price impact at h       i(h) = d * (m(t + h) - m(t)) what the maker lost
                                                          to informed flow

e = r(h) + i(h) exactly. All values are in price units (1.0 = $1 per share),
so 0.01 is one cent per share. Trades on the NO token are mapped into the YES
frame: a NO price q is a YES price 1 - q, and buying NO is selling YES.

The reference mid comes from the 1-minute price series. To avoid look-ahead,
m(t) is the latest bucket that had fully closed by time t.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

HORIZONS = (60, 300, 900)


@dataclass
class Trades:
    ts: np.ndarray  # seconds
    d: np.ndarray  # +1 taker bought YES, -1 taker sold YES
    p: np.ndarray  # YES-frame price
    size: np.ndarray  # shares

    @classmethod
    def from_rows(cls, rows) -> "Trades":
        """rows: (timestamp, side, outcome_index, price, size); side +1 BUY / -1 SELL
        of the traded outcome token, as served by the Data API (taker side)."""
        a = np.asarray(rows, float).reshape(-1, 5)
        ts, side, oi, price, size = a.T
        yes = oi == 0
        p = np.where(yes, price, 1 - price)
        d = np.where(yes, side, -side)
        o = np.argsort(ts, kind="stable")
        return cls(ts[o], d[o], p[o], size[o])


class Mid:
    """Step-function reference price from a bucketed series, no look-ahead."""

    def __init__(self, series, bucket: int = 60):
        a = np.asarray(series, float).reshape(-1, 2)
        o = np.argsort(a[:, 0])
        self.t = a[o, 0] + bucket  # time at which each bucket is known
        self.v = a[o, 1]

    def __call__(self, t: np.ndarray) -> np.ndarray:
        k = np.searchsorted(self.t, t, side="right") - 1
        out = np.full(np.shape(t), np.nan)
        ok = k >= 0
        out[ok] = self.v[k[ok]]
        return out


@dataclass
class Markouts:
    ts: np.ndarray
    size: np.ndarray
    eff: np.ndarray  # (n,)
    realized: dict[int, np.ndarray]
    impact: dict[int, np.ndarray]
    p: np.ndarray


def markouts(tr: Trades, mid: Mid, horizons=HORIZONS, t_end: float | None = None,
             pmin: float = 0.02, pmax: float = 0.98) -> Markouts:
    """Per-trade decomposition. Trades whose horizon runs past t_end (e.g. a
    15-minute market's close) are dropped for that horizon, as are trades at
    near-certain prices, where one tick is most of the payoff."""
    keep = (tr.p > pmin) & (tr.p < pmax)
    if t_end is not None:
        keep &= tr.ts <= t_end
    ts, d, p, s = tr.ts[keep], tr.d[keep], tr.p[keep], tr.size[keep]
    m0 = mid(ts)
    eff = d * (p - m0)
    R, I = {}, {}
    for h in horizons:
        mh = mid(ts + h)
        bad = np.isnan(mh) | np.isnan(m0)
        if t_end is not None:
            bad |= ts + h > t_end
        R[h] = np.where(bad, np.nan, d * (p - mh))
        I[h] = np.where(bad, np.nan, d * (mh - m0))
    return Markouts(ts, s, eff, R, I, p)


def wmean(x: np.ndarray, w: np.ndarray) -> float:
    ok = np.isfinite(x)
    return float((x[ok] * w[ok]).sum() / w[ok].sum()) if ok.any() and w[ok].sum() > 0 else float("nan")


def summarize(mk: Markouts, horizons=HORIZONS) -> dict:
    out = {"n": int(len(mk.ts)), "shares": float(mk.size.sum()), "eff": wmean(mk.eff, mk.size)}
    for h in horizons:
        out[f"realized_{h}"] = wmean(mk.realized[h], mk.size)
        out[f"impact_{h}"] = wmean(mk.impact[h], mk.size)
    return out
