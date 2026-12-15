"""Before/after study and market ranking on top of per-trade markouts."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

import numpy as np

from .markouts import HORIZONS, Mid, Trades, markouts, wmean

# Event times (UTC epoch seconds)
NEX_PAUSE = (1797228000, 1797238800)  # 2026-12-14 06:00-09:00 UTC: cutover pause + close-only, excluded
DELAY_CHANGE = (1797606000, 1797609600)  # 2026-12-18 15:00-16:00 UTC: crypto taker delay 150 -> 100 ms


@dataclass
class Market:
    key: str
    group: str  # e.g. "crypto15m" or "control"
    trades: list  # (ts, side, outcome_index, price, size)
    prices: list  # (ts, price) 1-minute YES series
    t_end: float | None = None
    meta: dict = field(default_factory=dict)


def periods(nex=NEX_PAUSE, delay=DELAY_CHANGE):
    return [("pre-NEX", -np.inf, nex[0]), ("NEX", nex[1], delay[0]), ("NEX + 100ms", delay[1], np.inf)]


@dataclass
class Cell:
    n: int
    shares: float
    eff: float
    realized: dict
    impact: dict
    ci: dict  # metric -> (lo, hi)
    clusters: int


def _cluster_stats(rows, horizons, n_boot, rng):
    """rows: list of (cluster_id, size, eff, {h: r}, {h: i}) arrays per trade.
    Size-weighted means with a cluster bootstrap (clusters = market-days)."""
    by = defaultdict(list)
    for cid, s, e, R, I in rows:
        by[cid].append((s, e, R, I))
    cids = list(by)
    agg = {}
    for c in cids:
        S = np.concatenate([x[0] for x in by[c]])
        E = np.concatenate([x[1] for x in by[c]])
        Rh = {h: np.concatenate([x[2][h] for x in by[c]]) for h in horizons}
        Ih = {h: np.concatenate([x[3][h] for x in by[c]]) for h in horizons}
        agg[c] = (S, E, Rh, Ih)

    def stat(sel):
        S = np.concatenate([agg[c][0] for c in sel])
        E = np.concatenate([agg[c][1] for c in sel])
        out = {"eff": wmean(E, S)}
        for h in horizons:
            out[f"r{h}"] = wmean(np.concatenate([agg[c][2][h] for c in sel]), S)
            out[f"i{h}"] = wmean(np.concatenate([agg[c][3][h] for c in sel]), S)
        return out, S

    point, S = stat(cids)
    boots = defaultdict(list)
    for _ in range(n_boot):
        sel = [cids[k] for k in rng.integers(0, len(cids), len(cids))]
        b, _ = stat(sel)
        for k, v in b.items():
            boots[k].append(v)
    ci = {k: (float(np.nanpercentile(v, 2.5)), float(np.nanpercentile(v, 97.5))) for k, v in boots.items()}
    return point, ci, int(len(S)), float(S.sum()), len(cids), boots


def study(markets: list[Market], horizons=HORIZONS, n_boot: int = 300, seed: int = 0,
          nex=NEX_PAUSE, delay=DELAY_CHANGE) -> dict:
    rng = np.random.default_rng(seed)
    P = periods(nex, delay)
    rows = defaultdict(list)  # (group, period) -> rows
    for m in markets:
        if not m.trades or not m.prices:
            continue
        mk = markouts(Trades.from_rows(m.trades), Mid(m.prices), horizons, t_end=m.t_end)
        for name, a, b in P:
            sel = (mk.ts >= a) & (mk.ts < b)
            if not sel.any():
                continue
            # clusters: hours for short-lived rolling markets (consecutive 15m
            # markets share the same underlying path within an hour), days otherwise
            width = 3600 if m.t_end is not None else 86400
            days = (mk.ts[sel] // width).astype(int)
            for dday in np.unique(days):
                s2 = np.flatnonzero(sel)[days == dday]
                cid = (m.meta.get("series", m.key), int(dday))
                rows[(m.group, name)].append((cid, mk.size[s2], mk.eff[s2],
                                              {h: mk.realized[h][s2] for h in horizons},
                                              {h: mk.impact[h][s2] for h in horizons}))
    cells, boots = {}, {}
    for key, rs in rows.items():
        point, ci, n, shares, nclu, b = _cluster_stats(rs, horizons, n_boot, rng)
        cells[key] = {"n": n, "shares": shares, "clusters": nclu, **point,
                      "ci": {k: list(v) for k, v in ci.items()}}
        boots[key] = b
    # difference-in-differences for the taker-delay change: crypto vs control,
    # (NEX + 100ms) minus (NEX), bootstrap draws combined independently
    did = {}
    names = [p[0] for p in P]
    groups = sorted({g for g, _ in cells})
    treat = [g for g in groups if g != "control"]
    if "control" in groups:
        for g in treat:
            keys = [(g, names[1]), (g, names[2]), ("control", names[1]), ("control", names[2])]
            if all(k in boots for k in keys):
                for metric in ["eff"] + [f"r{h}" for h in horizons] + [f"i{h}" for h in horizons]:
                    arr = [np.asarray(boots[k][metric]) for k in keys]
                    draws = (arr[1] - arr[0]) - (arr[3] - arr[2])
                    pt = (cells[keys[1]][metric] - cells[keys[0]][metric]) - (cells[keys[3]][metric] - cells[keys[2]][metric])
                    did[f"{g}:{metric}"] = {"estimate": pt, "ci": [float(np.nanpercentile(draws, 2.5)),
                                                                     float(np.nanpercentile(draws, 97.5))]}
    return {"periods": [[n, float(a), float(b)] for n, a, b in P], "horizons": list(horizons),
            "cells": {f"{g}|{p}": v for (g, p), v in sorted(cells.items())}, "did_taker_delay": did}


def rank(markets: list[Market], horizon: int = 300, min_trades: int = 50) -> list[dict]:
    """Rank markets by what a maker kept per share after `horizon` seconds."""
    out = []
    for m in markets:
        if not m.trades or not m.prices:
            continue
        mk = markouts(Trades.from_rows(m.trades), Mid(m.prices), (horizon,), t_end=m.t_end)
        if len(mk.ts) < min_trades:
            continue
        e, r = wmean(mk.eff, mk.size), wmean(mk.realized[horizon], mk.size)
        out.append({"key": m.key, "question": m.meta.get("q", m.key), "trades": int(len(mk.ts)),
                    "shares": float(mk.size.sum()), "eff": e, "realized": r,
                    "toxicity": (e - r) / e if e and np.isfinite(e) and e > 0 else float("nan")})
    out.sort(key=lambda x: -x["realized"] if np.isfinite(x["realized"]) else np.inf)
    return out


def format_study(res: dict) -> str:
    h = res["horizons"]
    L = ["cents per share, size-weighted; [95% CI, cluster bootstrap over market-hours (rolling) / market-days]", ""]
    L.append(f"{'group':<10} {'period':<12} {'trades':>8} {'taker paid':>18} "
             + " ".join(f"{'maker kept '+str(x//60)+'m':>20}" for x in h))
    for key, c in res["cells"].items():
        g, p = key.split("|")
        f = lambda k: f"{100*c[k]:>6.2f} [{100*c['ci'][k][0]:.2f},{100*c['ci'][k][1]:.2f}]"
        L.append(f"{g:<10} {p:<12} {c['n']:>8,} {f('eff'):>18} " + " ".join(f"{f('r'+str(x)):>20}" for x in h))
    if res["did_taker_delay"]:
        L += ["", "taker delay 150 -> 100 ms, crypto minus control (difference-in-differences), cents/share"]
        for k, v in res["did_taker_delay"].items():
            L.append(f"  {k:<22} {100*v['estimate']:+.3f}  [{100*v['ci'][0]:+.3f}, {100*v['ci'][1]:+.3f}]")
    return "\n".join(L)
