"""makerscope command line.

    makerscope collect --since 2026-12-08        # crypto Up/Down + control markets -> makerscope.sqlite
    makerscope study                             # before/after NEX and the taker-delay change
    makerscope rank --group control              # where makers keep the most spread
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time


def _ts(s: str) -> int:
    return int(dt.datetime.fromisoformat(s).replace(tzinfo=dt.timezone.utc).timestamp())


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="makerscope", description="Where market making pays on Polymarket")
    ap.add_argument("--db", default="makerscope.sqlite")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("collect")
    p.add_argument("--since", required=True, help="UTC date, e.g. 2026-12-08 (1-minute prices last ~7 days)")
    p.add_argument("--until", default=None)
    p.add_argument("--coins", default="btc,eth")
    p.add_argument("--controls", type=int, default=40)
    p = sub.add_parser("study")
    p.add_argument("--boot", type=int, default=300)
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("rank")
    p.add_argument("--group", default=None)
    p.add_argument("--horizon", type=int, default=300)
    p.add_argument("--top", type=int, default=20)
    a = ap.parse_args(argv)

    from .data import Archive, collect_controls, collect_updown, control_universe, markets_from_archive
    from .study import format_study, rank, study

    arch = Archive(a.db)
    if a.cmd == "collect":
        start = _ts(a.since)
        end = _ts(a.until) if a.until else int(time.time())
        print(f"crypto Up/Down {a.coins} ...", file=sys.stderr)
        collect_updown(arch, a.coins.split(","), start, end)
        print(f"{a.controls} control markets ...", file=sys.stderr)
        collect_controls(arch, control_universe(a.controls), start, end)
        print(f"done: {len(arch.keys('tr:'))} markets in {a.db}")
        return 0
    markets = markets_from_archive(arch)
    if a.cmd == "study":
        res = study(markets, n_boot=a.boot)
        print(json.dumps(res, indent=2) if a.json else format_study(res))
    else:
        ms = [m for m in markets if a.group is None or m.group == a.group]
        rows = rank(ms, horizon=a.horizon)[: a.top]
        print(f"{'market':<60} {'trades':>7} {'taker paid':>10} {'maker kept':>10} {'toxic':>6}")
        for r in rows:
            print(f"{r['question'][:60]:<60} {r['trades']:>7} {100*r['eff']:>9.2f}c {100*r['realized']:>9.2f}c "
                  f"{r['toxicity']:>6.0%}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
