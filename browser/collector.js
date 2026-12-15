// makerscope browser collector.
// Paste into the console of a tab open on https://data-api.polymarket.com/v2/status
// (same-origin, so no CORS issues). Data goes to this origin's IndexedDB
// ("makerscope" / "kv") using the same keys as the Python archive:
//   meta:<key>, tr:<key> [[ts, side, outcome_index, price, size]], px:<key> [[ts, price]]
// It backfills from SINCE, then refreshes every 20 minutes while the tab is open.
// 1-minute prices are kept by Polymarket for ~7 days, so gaps can be refilled within a week.
(async () => {
  const SINCE = 1796688000; // 2026-12-08 00:00 UTC
  const COINS = ['btc', 'eth', 'sol', 'xrp'];
  const MS = (window.MS = window.MS || {});
  MS.db = await new Promise((res, rej) => { const r = indexedDB.open('makerscope', 1); r.onupgradeneeded = () => r.result.createObjectStore('kv'); r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error); });
  MS.put = (k, v) => new Promise((res, rej) => { const tx = MS.db.transaction('kv', 'readwrite'); tx.objectStore('kv').put(v, k); tx.oncomplete = res; tx.onerror = () => rej(tx.error); });
  MS.get = (k) => new Promise((res, rej) => { const q = MS.db.transaction('kv').objectStore('kv').get(k); q.onsuccess = () => res(q.result); q.onerror = () => rej(q.error); });
  MS.keys = () => new Promise((res, rej) => { const q = MS.db.transaction('kv').objectStore('kv').getAllKeys(); q.onsuccess = () => res(q.result); q.onerror = () => rej(q.error); });
  MS.fetchJSON = async (url) => { for (let a = 0; a < 6; a++) { const r = await fetch(url); if (r.ok) return r.json(); if (r.status === 429 || r.status >= 500) { await new Promise(s => setTimeout(s, 1000 * 2 ** a)); continue; } throw new Error(r.status + ' ' + url.slice(0, 80)); } throw new Error('retries ' + url.slice(0, 80)); };
  MS.trades = async (cond, since) => { let out = [], cursor = null; for (let i = 0; i < 400; i++) { const j = await MS.fetchJSON('/v2/trades?condition=' + cond + '&limit=1000' + (cursor ? '&cursor=' + encodeURIComponent(cursor) : '')); const d = j.data || []; for (const t of d) out.push([t.timestamp, t.side === 'BUY' ? 1 : -1, t.outcome_index, t.price, t.size]); const pg = j.pagination || {}; if (!d.length || d[d.length - 1].timestamp < since || !pg.has_more || !pg.next_cursor) break; cursor = pg.next_cursor; } return out.filter(t => t[0] >= since); };
  MS.prices = async (tok, s, e) => { let out = [], cursor = null; for (let i = 0; i < 60; i++) { const j = await MS.fetchJSON('/v2/prices-history?token_id=' + tok + '&start=' + s + '&end=' + e + '&bucket_seconds=60&limit=1000' + (cursor ? '&cursor=' + encodeURIComponent(cursor) : '')); for (const p of (j.data || [])) out.push([p.timestamp, p.price]); const pg = j.pagination || {}; if (!pg.has_more || !pg.next_cursor) break; cursor = pg.next_cursor; } return out; };
  MS.stats = MS.stats || { done: 0, skip: 0, fail: 0, none: 0, ctl: 0 }; MS.log = MS.log || [];
  MS.pool = async (jobs, n, fn) => { let i = 0; await Promise.all(Array.from({ length: n }, async () => { while (i < jobs.length) { const j = jobs[i++]; try { await fn(j); } catch (e) { MS.stats.fail++; MS.log.push(String(e).slice(0, 120)); } } })); };
  MS.crypto = async (coins, startTs, endTs) => {
    const slots = []; for (let t = startTs; t + 900 <= endTs; t += 900) for (const c of coins) slots.push([c, t]);
    await MS.pool(slots, 6, async ([c, t]) => {
      const slug = c + '-updown-15m-' + t; if (await MS.get('meta:' + slug)) { MS.stats.skip++; return; }
      const ev = await MS.fetchJSON('https://gamma-api.polymarket.com/events?slug=' + slug);
      if (!ev.length) { MS.stats.none++; await MS.put('meta:' + slug, { none: true }); return; }
      const m = ev[0].markets[0]; const tok = JSON.parse(m.clobTokenIds)[0];
      await MS.put('tr:' + slug, await MS.trades(m.conditionId, t - 3600));
      await MS.put('px:' + slug, await MS.prices(tok, t - 3600, t + 900));
      await MS.put('meta:' + slug, { group: 'crypto15m', coin: c, start: t, end: t + 900, q: m.question, cond: m.conditionId, tok });
      MS.stats.done++;
    });
  };
  MS.updateControls = async () => {
    const now = Math.floor(Date.now() / 1000);
    const metas = (await MS.keys()).filter(k => k.startsWith('meta:ctl:'));
    await MS.pool(metas, 4, async (mk) => {
      const k = mk.slice(5); const meta = await MS.get(mk); const tr = (await MS.get('tr:' + k)) || []; const px = (await MS.get('px:' + k)) || [];
      const lastT = tr.reduce((a, t) => Math.max(a, t[0]), SINCE); const lastP = px.reduce((a, p) => Math.max(a, p[0]), SINCE);
      const seen = new Set(tr.map(t => t.join(',')));
      for (const t of await MS.trades(meta.cond, lastT - 600)) { const s = t.join(','); if (!seen.has(s)) { tr.push(t); seen.add(s); } }
      for (const p of await MS.prices(meta.tok, lastP + 60, now)) if (p[0] > lastP) px.push(p);
      meta.end = now; await MS.put('tr:' + k, tr); await MS.put('px:' + k, px); await MS.put(mk, meta); MS.stats.ctl++;
    });
  };
  MS.tick = async () => {
    if (MS.busy) return; MS.busy = true;
    try { await MS.crypto(COINS, SINCE, Math.floor(Date.now() / 1000 / 900) * 900); await MS.updateControls(); MS.lastTick = new Date().toISOString(); await MS.put('status', { lastTick: MS.lastTick, stats: MS.stats }); }
    catch (e) { MS.log.push('tick ' + e); }
    MS.busy = false;
  };
  if (MS.timer) clearInterval(MS.timer);
  MS.timer = setInterval(MS.tick, 20 * 60 * 1000);
  MS.tick();
  console.log('makerscope collector running; check MS.stats / MS.lastTick');
})();
