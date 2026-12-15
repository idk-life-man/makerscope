"""Collect public Polymarket data into a local key-value archive.

Keys (same layout as the browser collector):
  meta:<key>  {"group", "start", "end", "q", "cond", "tok", "coin"?}
  tr:<key>    [[ts, side(+1 buy/-1 sell), outcome_index, price, size], ...]  taker side
  px:<key>    [[ts, price], ...]  1-minute YES price

Endpoints: Gamma /events, Data API v2 /trades and /prices-history. 1-minute
prices are only kept for about a week, so collect before they expire.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from .study import Market

GAMMA = "https://gamma-api.polymarket.com"
DATA = "https://data-api.polymarket.com/v2"
UA = {"User-Agent": "makerscope (+https://github.com/idk-life-man/makerscope)"}
MAX_SPAN = 15 * 86400
SKIP_TAGS = {"Crypto", "Sports", "Up or Down", "Esports", "Hit Price", "Crypto Prices", "Bitcoin", "Ethereum",
             "Games", "NFL", "NBA", "Soccer", "EPL", "NHL", "MLB", "Tennis"}


def _get(url: str, params: dict):
    q = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    req = urllib.request.Request(f"{url}?{q}", headers=UA)
    for attempt in range(6):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < 5:
                time.sleep(2 ** attempt)
                continue
            raise


class Archive:
    def __init__(self, path: str = "makerscope.sqlite"):
        if path != ":memory:" and os.path.dirname(path):
            os.makedirs(os.path.dirname(path), exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("create table if not exists kv (k text primary key, v text)")

    def put(self, k, v):
        self.db.execute("insert or replace into kv values (?, ?)", (k, json.dumps(v)))
        self.db.commit()

    def get(self, k):
        r = self.db.execute("select v from kv where k = ?", (k,)).fetchone()
        return json.loads(r[0]) if r else None

    def keys(self, prefix=""):
        return [r[0] for r in self.db.execute("select k from kv where k like ?", (prefix + "%",))]

    @classmethod
    def from_json(cls, path_or_dict, path=":memory:"):
        d = path_or_dict if isinstance(path_or_dict, dict) else json.load(open(path_or_dict))
        a = cls(path)
        a.db.executemany("insert or replace into kv values (?, ?)", [(k, json.dumps(v)) for k, v in d.items()])
        a.db.commit()
        return a


def fetch_trades(cond: str, since: int, get=_get) -> list:
    """Taker-side trades for one market, newest first from the API, back to `since`."""
    out, cursor = [], None
    for _ in range(400):
        page = get(f"{DATA}/trades", {"condition": cond, "limit": 1000, "cursor": cursor})
        d = page.get("data", [])
        out += [[t["timestamp"], 1 if t["side"] == "BUY" else -1, t["outcome_index"], t["price"], t["size"]] for t in d]
        pag = page.get("pagination") or {}
        if not d or d[-1]["timestamp"] < since or not pag.get("has_more") or not pag.get("next_cursor"):
            break
        cursor = pag["next_cursor"]
    return [t for t in out if t[0] >= since]


def fetch_prices(token: str, start: int, end: int, get=_get) -> list:
    out = []
    s = start
    while s < end:
        e = min(s + MAX_SPAN, end)
        cursor = None
        for _ in range(100):
            page = get(f"{DATA}/prices-history", {"token_id": token, "start": s, "end": e, "bucket_seconds": 60,
                                                  "limit": 1000, "cursor": cursor})
            out += [[p["timestamp"], p["price"]] for p in page.get("data", [])]
            pag = page.get("pagination") or {}
            if not pag.get("has_more") or not pag.get("next_cursor"):
                break
            cursor = pag["next_cursor"]
        s = e
    return out


def collect_updown(arch: Archive, coins, start: int, end: int, interval: int = 900, get=_get, workers: int = 6):
    """Rolling crypto Up/Down markets, slug <coin>-updown-15m-<window start>."""
    tag = {300: "5m", 900: "15m", 3600: "1h"}[interval]
    slots = [(c, t) for t in range(start - start % interval, end - interval + 1, interval) for c in coins]

    def one(slot):
        c, t = slot
        slug = f"{c}-updown-{tag}-{t}"
        if arch.get("meta:" + slug):
            return
        ev = get(f"{GAMMA}/events", {"slug": slug})
        if not ev:
            arch.put("meta:" + slug, {"none": True})
            return
        m = ev[0]["markets"][0]
        tok = json.loads(m["clobTokenIds"])[0] if isinstance(m["clobTokenIds"], str) else m["clobTokenIds"][0]
        arch.put("tr:" + slug, fetch_trades(m["conditionId"], t - 3600, get))
        arch.put("px:" + slug, fetch_prices(tok, t - 3600, t + interval, get))
        arch.put("meta:" + slug, {"group": f"crypto{tag}", "coin": c, "start": t, "end": t + interval,
                                  "q": m.get("question", ""), "cond": m["conditionId"], "tok": tok})

    _run(one, slots, workers)


def control_universe(n: int = 40, get=_get) -> list[dict]:
    out = []
    for offset in range(0, 600, 100):
        evs = get(f"{GAMMA}/events", {"active": "true", "closed": "false", "order": "volume24hr",
                                      "ascending": "false", "limit": 100, "offset": offset})
        for e in evs:
            tags = [t.get("label", "") for t in e.get("tags") or []]
            if SKIP_TAGS & set(tags):
                continue
            ms = []
            for m in e.get("markets") or []:
                if m.get("closed") or not m.get("active", True) or not m.get("clobTokenIds"):
                    continue
                p = float(json.loads(m.get("outcomePrices") or '["0"]')[0])
                if .05 < p < .95:
                    ms.append((float(m.get("volume24hr") or 0), m))
            for v, m in sorted(ms, key=lambda x: -x[0])[:2]:
                toks = json.loads(m["clobTokenIds"]) if isinstance(m["clobTokenIds"], str) else m["clobTokenIds"]
                out.append({"slug": m.get("slug"), "cond": m["conditionId"], "tok": toks[0], "q": m.get("question", ""),
                            "ev": e.get("title", ""), "tags": tags, "v24": v})
        if len(out) >= n * 2 or len(evs) < 100:
            break
    return sorted(out, key=lambda x: -x["v24"])[:n]


def collect_controls(arch: Archive, universe: list[dict], start: int, end: int, get=_get, workers: int = 4):
    def one(c):
        k = "ctl:" + c["slug"]
        arch.put("tr:" + k, fetch_trades(c["cond"], start, get))
        arch.put("px:" + k, fetch_prices(c["tok"], start, end, get))
        arch.put("meta:" + k, {"group": "control", "start": start, "end": end, **{x: c[x] for x in ("q", "ev", "cond", "tok", "v24")}})

    _run(one, universe, workers)


def _run(fn, items, workers):
    if workers <= 1:
        for x in items:
            fn(x)
        return
    with ThreadPoolExecutor(workers) as ex:
        list(ex.map(fn, items))


def markets_from_archive(arch: Archive) -> list[Market]:
    out = []
    for mk in arch.keys("meta:"):
        meta = arch.get(mk)
        if not meta or meta.get("none"):
            continue
        k = mk[5:]
        tr, px = arch.get("tr:" + k), arch.get("px:" + k)
        if not tr or not px:
            continue
        is_updown = meta["group"].startswith("crypto")
        meta = {**meta, "series": meta.get("coin", k)}
        out.append(Market(k, meta["group"], tr, px, t_end=meta["end"] if is_updown else None, meta=meta))
    return out
