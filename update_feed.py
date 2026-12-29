"""Builds feed.json for the app: Trump's filings, trades and group scores.

Trades: Open Cabinet (MIT), parsed from OGE Form 278-T. Prices: Yahoo Finance.
Run: python3 -I update_feed.py [output path]   (standard library only)
"""
import bisect, collections, concurrent.futures, csv, datetime as dt, io, json, os, random, re
import statistics as st, sys, time, urllib.error, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = sys.argv[1] if len(sys.argv) > 1 and __name__ == "__main__" else os.path.join(HERE, "..", "App", "Resources", "feed.json")
RAW = "https://raw.githubusercontent.com/tbrown034/open-cabinet/main/"
HORIZONS = {"7": 5, "30": 21, "90": 63}          # calendar days shown -> trading sessions
LARGE = 75_000                                    # range midpoint: $50,001 and up
MIN_BUYS = 20                                     # a filing counts for scoring from this many stocks
FIRST_PRICE = dt.date(2026, 1, 1)
SUFFIX = re.compile(r"\b(INC|CORP|CORPORATION|CO|COMPANY|LTD|LIMITED|PLC|NEW|COM|HLDGS?|HOLDINGS?|GROUP|GRP|THE|CL|CLASS|A|F|REIT|DEL|DE|SA|NV|LP|TR|TRUST|COMMON|STOCK|SHS|ADR|SPONSORED|ORD|INTL|INTERNATIONAL)\b")


def fetch(url, tries=4):
    for k in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
        except OSError:
            pass
        time.sleep(2 * (k + 1) + random.random())
    raise SystemExit(f"Could not fetch {url}")


def norm(name):
    s = re.sub(r"\(.*?\)", " ", name.upper())
    s = re.sub(r"[^A-Z0-9 ]", " ", s.replace(".COM", " ").replace("'", "").replace("&", " "))
    return re.sub(r"\s+", "", SUFFIX.sub(" ", s))


def published(url):
    """The document id holds the day OGE created the entry, as a Julian day number."""
    m = re.search(r"Index/[0-9A-F]{18}([0-9A-F]{6})", url)
    return dt.date.fromordinal(int(m[1], 16) - 1721425).isoformat()


def load_trades(only="Trump, Donald J."):
    """Rows of one official, or of all of them with None."""
    text = fetch(RAW + "public/data/all-transactions.csv").decode()
    lines = [l for l in io.StringIO(text) if not l.startswith("#")]
    rows = [r for r in csv.DictReader(lines) if only in (None, r["official_name"])]
    known, sec = collections.defaultdict(collections.Counter), {}
    for r in rows:
        if r["resolved_ticker"]:
            known[norm(r["description"])][r["resolved_ticker"]] += 1
    for e in json.loads(fetch(RAW + "data/meta/sources/sec-company-tickers.json")).values():
        sec.setdefault(norm(e["title"]), e["ticker"])
    for r in rows:
        r["pub"] = published(r["source_filing_url"])
        n, t = norm(r["description"]), ""
        if r["instrument_type"] == "common_stock":
            t = r["resolved_ticker"] or (known[n].most_common(1)[0][0] if n in known else sec.get(n, ""))
        r["t"] = t.replace(".", "-").upper()
        r["mid"] = int(r["amount_midpoint"] or 0)
    return rows


def load_prices(tickers, label="prices", allowed=0.05):
    cache = os.path.join(HERE, ".cache", f"{label}-{dt.date.today()}.json")
    if os.path.exists(cache):
        return {k: v for k, v in json.load(open(cache)).items() if v}
    a = int(time.mktime(FIRST_PRICE.timetuple()))

    def one(t):
        body = fetch(f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(t)}?period1={a}&period2={int(time.time())}&interval=1d")
        try:
            j = json.loads(body)["chart"]["result"][0]
            q, adj = j["indicators"]["quote"][0], j["indicators"]["adjclose"][0]["adjclose"]
            days = [[time.strftime("%Y-%m-%d", time.gmtime(s)), o, c, x]
                    for s, o, c, x in zip(j["timestamp"], q["open"], q["close"], adj) if o and c and x]
            return t, {"name": j["meta"].get("longName"), "d": days}
        except (TypeError, KeyError, IndexError):
            return t, None
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        out = dict(pool.map(one, sorted(tickers)))
    missing = [t for t, v in out.items() if not v]
    if len(missing) > allowed * len(out) or "SPY" in missing:
        raise SystemExit(f"{len(missing)} of {len(out)} prices missing; feed.json was left unchanged.")
    os.makedirs(os.path.dirname(cache), exist_ok=True)
    json.dump(out, open(cache, "w"))
    return {k: v for k, v in out.items() if v}


def score(rows, prices):
    """Share of stocks beating the S&P 500, averaged over filings so a big filing does not dominate."""
    cal = [d[0] for d in prices["SPY"]["d"]]
    by_day = {t: {d[0]: d for d in v["d"]} for t, v in prices.items()}

    def change(t, start, n):                      # next session's open -> close n sessions in
        if start + n > len(cal):
            return None
        a, b = by_day[t].get(cal[start]), by_day[t].get(cal[start + n - 1])
        return b[3] / (a[1] * a[3] / a[2]) - 1 if a and b else None

    def until(t, i, j):                           # open of session i -> open of session j, or the last close
        if j is None:
            return change(t, i, len(cal) - i)
        a, b = by_day[t].get(cal[i]), by_day[t].get(cal[j])
        return (b[1] * b[3] / b[2]) / (a[1] * a[3] / a[2]) - 1 if a and b else None

    sales = collections.defaultdict(set)          # ticker -> days a filing made a sale of it public
    for r in rows:
        if r["source_kind"] == "278-T" and r["t"] and r["type"].startswith("Sale"):
            sales[r["t"]].add(r["pub"])
    top = collections.defaultdict(dict)
    for r in rows:
        if r["source_kind"] == "278-T" and r["t"] in prices and r["type"] == "Purchase":
            top[r["pub"]][r["t"]] = max(top[r["pub"]].get(r["t"], 0), r["mid"])
    pubs = sorted(p for p in top if len(top[p]) >= MIN_BUYS)
    groups = {"large": lambda m: m >= LARGE, "small": lambda m: 0 < m < LARGE}
    out = {g: {} for g in groups}
    history = {p: {"published": p, "entry": cal[bisect.bisect_right(cal, p)], "groups": {}}
               for p in pubs if bisect.bisect_right(cal, p) < len(cal)}
    for days, n in HORIZONS.items():
        acc = {g: {"hit": [], "ctl": [], "gain": [], "n": 0} for g in groups}
        for p in pubs:
            i = bisect.bisect_right(cal, p)
            spy = change("SPY", i, n)
            if spy is None:
                continue
            got = {t: c for t in prices if t != "SPY" and (c := change(t, i, n)) is not None}
            ctl = [c > spy for t, c in got.items() if t not in top[p]]
            for g, ok in groups.items():
                mine = [got[t] for t, m in top[p].items() if ok(m) and t in got]
                if len(mine) < 5:
                    continue
                a = acc[g]
                a["hit"].append(100 * st.mean(c > spy for c in mine))
                a["ctl"].append(100 * st.mean(ctl))
                a["gain"] += mine
                a["n"] += len(mine)
        for g, a in acc.items():
            if a["hit"]:
                gains = sorted(a["gain"])
                out[g][days] = {"score": round(st.mean(a["hit"])), "typical": round(st.mean(a["ctl"])),
                                "low": round(min(a["hit"])), "high": round(max(a["hit"])),
                                "filings": len(a["hit"]), "buys": a["n"],
                                "middle": round(100 * st.median(gains), 1),
                                "worst": round(100 * gains[len(gains) // 10], 1)}
    # What each past alert made: equal parts of every stock in it, bought at the next open.
    for p, h in history.items():
        i = bisect.bisect_right(cal, p)
        for g, ok in groups.items():
            names = [t for t, m in top[p].items() if ok(m)]
            if len(names) < 5:
                continue
            res = {}
            for label, n in [*HORIZONS.items(), ("now", len(cal) - i)]:
                spy = change("SPY", i, n)
                gains = {t: c for t in names if (c := change(t, i, n)) is not None}
                if spy is None or not gains:
                    continue
                others = [c for t in prices if t != "SPY" and t not in top[p] and (c := change(t, i, n)) is not None]
                lo, hi = min(gains, key=gains.get), max(gains, key=gains.get)
                res[label] = {"gain": round(100 * st.mean(gains.values()), 2), "market": round(100 * spy, 2),
                              "others": round(100 * st.mean(others), 2),
                              "stocks": len(gains), "rose": sum(c > 0 for c in gains.values()),
                              "best": hi, "bestGain": round(100 * gains[hi], 1),
                              "worst": lo, "worstGain": round(100 * gains[lo], 1)}
            # "sold": each stock is sold at the next open after a later filing shows him selling it.
            exits = {}
            for t in names:
                j = next((bisect.bisect_right(cal, q) for q in sorted(sales[t]) if q > p), None)
                exits[t] = j if j is not None and j < len(cal) else None
            gains = {t: c for t in names if (c := until(t, i, exits[t])) is not None}
            closed = sum(exits[t] is not None for t in gains)
            if closed:
                rest = [t for t in prices if t != "SPY" and t not in top[p]]
                typical = {j: st.mean(c for t in rest if (c := until(t, i, j)) is not None) for j in set(exits.values())}
                lo, hi = min(gains, key=gains.get), max(gains, key=gains.get)
                res["sold"] = {"gain": round(100 * st.mean(gains.values()), 2),
                               "market": round(100 * st.mean(until("SPY", i, exits[t]) for t in gains), 2),
                               "others": round(100 * st.mean(typical[exits[t]] for t in gains), 2),
                               "stocks": len(gains), "rose": sum(c > 0 for c in gains.values()), "closed": closed,
                               "best": hi, "bestGain": round(100 * gains[hi], 1),
                               "worst": lo, "worstGain": round(100 * gains[lo], 1)}
            h["groups"][g] = res
    return out, cal, sorted(history.values(), key=lambda h: h["published"], reverse=True)


def main():
    rows = load_trades()
    prices = load_prices({r["t"] for r in rows if r["t"]} | {"SPY"})
    scores, cal, history = score(rows, prices)
    filings = []
    recent = collections.defaultdict(list)
    for r in rows:
        if r["source_kind"] == "278-T":
            recent[r["source_filing_url"]].append(r)
    for url, rs in sorted(recent.items(), key=lambda x: x[1][0]["pub"], reverse=True)[:8]:
        i = bisect.bisect_right(cal, rs[0]["pub"])
        entry = dt.date.fromisoformat(cal[i]) if i < len(cal) else dt.date.fromisoformat(rs[0]["pub"]) + dt.timedelta(1)
        # Price at the first open after the filing became public, for "since public" in the app.
        opens = {t: round(d[1], 4) for t in {r["t"] for r in rs} if t in prices and i < len(cal)
                 for d in prices[t]["d"] if d[0] == cal[i]}
        trades = [{"ticker": r["t"], "name": (prices.get(r["t"]) or {}).get("name") or r["description"],
                   "kind": r["instrument_type"], "buy": r["type"] == "Purchase", "date": r["date"],
                   "mid": r["mid"]} for r in rs]
        filings.append({"id": re.search(r"Index/([0-9A-F]{32})", url)[1], "published": rs[0]["pub"],
                        "windowEnds": (entry + dt.timedelta(30)).isoformat(), "pdf": urllib.parse.quote(url, safe=":/$%+()"),
                        "opens": opens, "trades": sorted(trades, key=lambda t: (-t["mid"], t["name"]))})
    feed = {"version": 1, "generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "pricesThrough": cal[-1], "scores": scores, "history": history, "filings": filings}
    if len(filings) < 5 or "30" not in scores["large"]:
        raise SystemExit("Result looks incomplete; feed.json was left unchanged.")
    os.makedirs(os.path.dirname(os.path.abspath(OUT)), exist_ok=True)
    tmp = OUT + ".tmp"
    json.dump(feed, open(tmp, "w"), separators=(",", ":"))
    os.replace(tmp, OUT)
    print(json.dumps(scores, indent=1))
    for f in filings:
        print(f["published"], f["windowEnds"], len(f["trades"]), "bought", sum(t["buy"] for t in f["trades"]))


if __name__ == "__main__":
    main()
