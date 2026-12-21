// makerscope in-browser study: same math as src/makerscope/{markouts,study}.py,
// run on the IndexedDB archive the collector builds. Exposes MSS.run(opts) -> result.
// Bootstrap uses per-cluster sufficient statistics (sum w, sum w*x per metric),
// which gives the identical size-weighted means as concatenating the trades.
(function (g) {
  const H = [60, 300, 900];
  const NEX = [1797228000, 1797238800], DELAY = [1797606000, 1797609600];
  const METRICS = ['eff'].concat(H.map(h => 'r' + h), H.map(h => 'i' + h));
  function periods(nex, delay) { return [['pre-NEX', -Infinity, nex[0]], ['NEX', nex[1], delay[0]], ['NEX + 100ms', delay[1], Infinity]]; }
  function rng(seed) { let s = (seed >>> 0) || 1; return () => { s ^= s << 13; s >>>= 0; s ^= s >>> 17; s ^= s << 5; s >>>= 0; return s / 4294967296; }; }
  function mid(series, bucket = 60) {
    const a = series.slice().sort((x, y) => x[0] - y[0]); const t = a.map(x => x[0] + bucket), v = a.map(x => x[1]);
    return (q) => { let lo = 0, hi = t.length; while (lo < hi) { const m = (lo + hi) >> 1; if (t[m] <= q) lo = m + 1; else hi = m; } return lo - 1 >= 0 ? v[lo - 1] : NaN; };
  }
  // returns per-trade rows {ts, s, eff, r:{h}, i:{h}}
  function markouts(trades, prices, tEnd, pmin = 0.02, pmax = 0.98) {
    const M = mid(prices);
    const rows = trades.map(([ts, side, oi, price, size]) => oi === 0 ? [ts, side, price, size] : [ts, -side, 1 - price, size]);
    rows.sort((a, b) => a[0] - b[0]);
    const out = [];
    for (const [ts, d, p, s] of rows) {
      if (!(p > pmin && p < pmax)) continue;
      if (tEnd != null && !(ts <= tEnd)) continue;
      const m0 = M(ts); const o = { ts, s, eff: d * (p - m0), r: {}, i: {} };
      for (const h of H) { const mh = M(ts + h); const bad = isNaN(mh) || isNaN(m0) || (tEnd != null && ts + h > tEnd); o.r[h] = bad ? NaN : d * (p - mh); o.i[h] = bad ? NaN : d * (mh - m0); }
      out.push(o);
    }
    return out;
  }
  function vals(o, k) { return k === 'eff' ? o.eff : k[0] === 'r' ? o.r[+k.slice(1)] : o.i[+k.slice(1)]; }
  function pct(arr, q) { const a = arr.filter(x => isFinite(x)).sort((x, y) => x - y); if (!a.length) return NaN; const pos = (a.length - 1) * q / 100, lo = Math.floor(pos), hi = Math.ceil(pos); return a[lo] + (a[hi] - a[lo]) * (pos - lo); }
  function run({ markets, nBoot = 300, seed = 0, nex = NEX, delay = DELAY }) {
    const P = periods(nex, delay); const cl = new Map(); // key group|period -> Map(cid -> stats)
    for (const m of markets) {
      if (!m.trades || !m.trades.length || !m.prices || !m.prices.length) continue;
      const mk = markouts(m.trades, m.prices, m.tEnd);
      const width = m.tEnd != null ? 3600 : 86400;
      for (const o of mk) for (const [name, a, b] of P) {
        if (!(o.ts >= a && o.ts < b)) continue;
        const key = m.group + '|' + name; if (!cl.has(key)) cl.set(key, new Map());
        const cid = m.series + '#' + Math.floor(o.ts / width); const C = cl.get(key);
        let st = C.get(cid); if (!st) { st = { n: 0, S: 0, sw: {}, swx: {} }; for (const k of METRICS) { st.sw[k] = 0; st.swx[k] = 0; } C.set(cid, st); }
        st.n++; st.S += o.s;
        for (const k of METRICS) { const x = vals(o, k); if (isFinite(x)) { st.sw[k] += o.s; st.swx[k] += o.s * x; } }
      }
    }
    const R = rng(seed + 1), cells = {}, boots = {};
    const keys = [...cl.keys()].sort();
    for (const key of keys) {
      const sts = [...cl.get(key).values()];
      const stat = (sel) => { const o = {}; for (const k of METRICS) { let w = 0, wx = 0; for (const s of sel) { w += s.sw[k]; wx += s.swx[k]; } o[k] = w > 0 ? wx / w : NaN; } return o; };
      const point = stat(sts); const b = {}; for (const k of METRICS) b[k] = [];
      for (let it = 0; it < nBoot; it++) { const sel = []; for (let j = 0; j < sts.length; j++) sel.push(sts[Math.floor(R() * sts.length)]); const s = stat(sel); for (const k of METRICS) b[k].push(s[k]); }
      const ci = {}; for (const k of METRICS) ci[k] = [pct(b[k], 2.5), pct(b[k], 97.5)];
      cells[key] = { n: sts.reduce((a, s) => a + s.n, 0), shares: sts.reduce((a, s) => a + s.S, 0), clusters: sts.length, ...point, ci };
      boots[key] = b;
    }
    const did = {}; const names = P.map(p => p[0]);
    const groups = [...new Set(keys.map(k => k.split('|')[0]))];
    if (groups.includes('control')) for (const gname of groups.filter(x => x !== 'control')) {
      const ks = [gname + '|' + names[1], gname + '|' + names[2], 'control|' + names[1], 'control|' + names[2]];
      if (!ks.every(k => boots[k])) continue;
      for (const k of METRICS) {
        const d = boots[ks[0]][k].map((_, j) => (boots[ks[1]][k][j] - boots[ks[0]][k][j]) - (boots[ks[3]][k][j] - boots[ks[2]][k][j]));
        const pt = (cells[ks[1]][k] - cells[ks[0]][k]) - (cells[ks[3]][k] - cells[ks[2]][k]);
        did[gname + ':' + k] = { estimate: pt, ci: [pct(d, 2.5), pct(d, 97.5)] };
      }
    }
    return { horizons: H, cells, did_taker_delay: did };
  }
  function rank(markets, horizon = 300, minTrades = 50) {
    const out = [];
    for (const m of markets) {
      if (!m.trades || !m.trades.length || !m.prices || !m.prices.length) continue;
      const mk = markouts(m.trades, m.prices, m.tEnd); if (mk.length < minTrades) continue;
      let w = 0, we = 0, wr = 0, wrw = 0; for (const o of mk) { w += o.s; if (isFinite(o.eff)) we += o.s * o.eff; const r = o.r[horizon]; if (isFinite(r)) { wr += o.s * r; wrw += o.s; } }
      let ew = 0; for (const o of mk) if (isFinite(o.eff)) ew += o.s;
      const e = ew ? we / ew : NaN, r = wrw ? wr / wrw : NaN;
      out.push({ key: m.key, question: m.q || m.key, trades: mk.length, shares: w, eff: e, realized: r, toxicity: e > 0 ? (e - r) / e : NaN });
    }
    out.sort((a, b) => (isFinite(b.realized) ? b.realized : -Infinity) - (isFinite(a.realized) ? a.realized : -Infinity));
    return out;
  }
  g.MSS = { run, rank, markouts, H, NEX, DELAY };
})(typeof window !== 'undefined' ? window : globalThis);
if (typeof module !== 'undefined') module.exports = globalThis.MSS;
