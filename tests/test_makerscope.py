import json

import numpy as np
import pytest

from makerscope import Market, Mid, Trades, markouts, rank, study
from makerscope.data import Archive, collect_updown, fetch_prices, fetch_trades, markets_from_archive


def synth_market(seed, n=3000, half_spread=0.01, informed=0.0, t0=0, dur=86400, vol=0.002, key="m", group="g",
                 no_frac=0.3):
    """A latent value V (random walk, published as 1-minute buckets). Takers
    trade at V +- half_spread; informed takers trade in the direction of V's
    move over the next 5 minutes."""
    rng = np.random.default_rng(seed)
    T = np.arange(t0, t0 + dur + 3600, 60)
    V = np.clip(0.5 + np.cumsum(rng.normal(0, vol, len(T))), 0.05, 0.95)
    prices = [[int(t), float(v)] for t, v in zip(T, V)]
    ts = np.sort(rng.uniform(t0 + 120, t0 + dur, n))
    rows = []
    for t in ts:
        k = int((t - t0) // 60)
        v_now = V[k - 1]  # last fully closed bucket = what the mid shows
        v_fut = V[min(k + 4, len(V) - 1)]
        if rng.random() < informed:
            d = 1 if v_fut > v_now else -1
        else:
            d = rng.choice([-1, 1])
        p = v_now + d * half_spread
        if rng.random() < no_frac:  # same trade expressed on the NO token
            rows.append([t, -d, 1, 1 - p, 10.0])
        else:
            rows.append([t, d, 0, p, 10.0])
    return Market(key, group, rows, prices, meta={"q": key, "series": key})


def test_identity_and_spread_recovery():
    m = synth_market(0, half_spread=0.012)
    mk = markouts(Trades.from_rows(m.trades), Mid(m.prices))
    assert np.nanmean(np.abs(mk.eff - 0.012)) < 1e-9  # NO-token trades mapped correctly
    for h in (60, 300, 900):
        ok = np.isfinite(mk.realized[h])
        assert np.allclose(mk.eff[ok], mk.realized[h][ok] + mk.impact[h][ok])


def test_informed_flow_shows_up_as_impact():
    calm = markouts(Trades.from_rows(synth_market(1, informed=0.0).trades), Mid(synth_market(1).prices))
    m = synth_market(1, informed=0.8)
    toxic = markouts(Trades.from_rows(m.trades), Mid(m.prices))
    w = lambda x, s: np.nansum(x * s) / s[np.isfinite(x)].sum()
    assert abs(w(calm.impact[300], calm.size)) < 0.002
    # expected ~ informed * E|dV over 5 min| = 0.8 * 0.002*sqrt(5)*sqrt(2/pi) ~ 0.0029
    assert w(toxic.impact[300], toxic.size) > 0.002
    assert w(toxic.realized[300], toxic.size) < w(calm.realized[300], calm.size)


def test_mid_has_no_lookahead():
    mid = Mid([[0, .3], [60, .4], [120, .5]])
    assert np.isnan(mid(np.array([59.0]))[0])
    assert mid(np.array([60.0, 119.0, 120.0, 180.0])).tolist() == [.3, .3, .4, .5]


def test_t_end_drops_horizons_past_close():
    m = synth_market(2, n=200, dur=900)
    mk = markouts(Trades.from_rows(m.trades), Mid(m.prices), t_end=900)
    assert np.all(np.isnan(mk.realized[900]))  # nothing has 15 minutes left before close


def test_did_recovers_planted_effect():
    # after the event, treatment markets get more toxic flow; controls don't change
    E = 86400 * 2
    nex, delay = (86400 - 10, 86400), (E - 10, E)
    ms = []
    for i in range(12):
        for period, t0 in (("a", 86400), ("b", E)):
            inf_t = 0.1 if period == "a" else 0.6
            ms.append(synth_market(100 + i * 2 + (period == "b"), n=800, t0=t0, dur=86000, informed=inf_t,
                                   key=f"t{i}{period}", group="crypto"))
            ms.append(synth_market(500 + i * 2 + (period == "b"), n=800, t0=t0, dur=86000, informed=0.1,
                                   key=f"c{i}{period}", group="control"))
    res = study(ms, n_boot=150, nex=nex, delay=delay)
    did = res["did_taker_delay"]["crypto:r300"]
    # planted: +0.5 informed share -> about -0.5 * 0.0036 = -0.0018 per share
    assert did["estimate"] < -0.001 and did["ci"][1] < 0  # makers kept less after, significantly
    assert res["did_taker_delay"]["crypto:eff"]["ci"][0] < 0 < res["did_taker_delay"]["crypto:eff"]["ci"][1]


def test_rank_orders_by_realized():
    ms = [synth_market(7, informed=0.0, key="nice"), synth_market(8, informed=0.9, key="toxic")]
    r = rank(ms)
    assert [x["key"] for x in r] == ["nice", "toxic"]
    assert r[1]["toxicity"] > 0.25


class FakeAPI:
    def __init__(self):
        self.m = synth_market(9, n=1500, dur=900, t0=1_800_000_000)
        self.calls = []

    def __call__(self, url, params):
        self.calls.append((url, dict(params)))
        if url.endswith("/events"):
            if params.get("slug") == "btc-updown-15m-1800000000":
                return [{"markets": [{"conditionId": "c1", "clobTokenIds": json.dumps(["t1", "t2"]), "question": "BTC?"}]}]
            return []
        if url.endswith("/trades"):
            rows = sorted(self.m.trades, key=lambda r: -r[0])
            page = int(params.get("cursor") or 0)
            chunk = rows[page * 1000:(page + 1) * 1000]
            data = [{"timestamp": int(r[0]), "side": "BUY" if r[1] > 0 else "SELL", "outcome_index": r[2],
                     "price": r[3], "size": r[4]} for r in chunk]
            more = (page + 1) * 1000 < len(rows)
            return {"data": data, "pagination": {"has_more": more, "next_cursor": str(page + 1) if more else None}}
        if url.endswith("/prices-history"):
            assert params["end"] - params["start"] <= 15 * 86400
            pts = [p for p in self.m.prices if params["start"] <= p[0] < params["end"]]
            return {"data": [{"timestamp": t, "price": v} for t, v in pts], "pagination": {"has_more": False}}
        raise AssertionError(url)


def test_collect_and_load_archive():
    api = FakeAPI()
    arch = Archive(":memory:")
    collect_updown(arch, ["btc"], 1_800_000_000, 1_800_000_000 + 1800, get=api, workers=1)
    ms = markets_from_archive(arch)
    assert len(ms) == 1 and ms[0].group == "crypto15m" and ms[0].t_end == 1_800_000_900
    assert len(ms[0].trades) == 1500  # paginated past 1000
    assert arch.get("meta:btc-updown-15m-1800000900") == {"none": True}
    assert fetch_prices("t1", 0, 40 * 86400, get=lambda u, p: (api.calls.append((u, p)) or {"data": []})) == []
    long = [c for c in api.calls if c[1].get("token_id") == "t1" and c[1].get("end", 0) - c[1].get("start", 0) > 0]
    assert all(c[1]["end"] - c[1]["start"] <= 15 * 86400 for c in long)
