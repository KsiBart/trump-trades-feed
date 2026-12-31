"""Builds reports.json: every stock trade report of the president, the cabinet and the House in the last 12 months.
When a source fails, its part of the last reports.json stays; the workflow checks the result with check.py.

House: yearly index and PDFs of the Clerk of the House, read by column position (pdfplumber).
President and cabinet: Open Cabinet (MIT), parsed from OGE Form 278-T. Prices: Yahoo Finance.
Run after update_feed.py, whose feed.json holds the scores:  python3 -I reports.py [output path]
"""
import bisect, collections, concurrent.futures, datetime as dt, io, json, os, re, statistics as st, sys, zipfile
import urllib.error, urllib.request
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import update_feed as uf, details

OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "reports.json")
READ = os.path.join(HERE, "house.json")            # House reports already read, so each PDF is fetched once
READER = 1                                        # raise it when read_pdf changes, to read them all again
CLERK = "https://disclosures-clerk.house.gov/public_disc/"
YEAR = 365                                        # days of reports that count for people and typical delays
WINDOW = 90                                       # days of reports whose trades the app and site show
LOWS = [1, 1_001, 15_001, 50_001, 100_001, 250_001, 500_001, 1_000_001, 5_000_001, 25_000_001, 50_000_001]
MIDS = [500, 8_000, 32_500, 75_000, 175_000, 375_000, 750_000, 3_000_000, 15_000_000, 37_500_000, 75_000_000]
ACCEPT = bool(os.environ.get("ACCEPT_SMALLER"))   # set by hand after a source really removed reports
STATES = dict(s.split(":") for s in (
    "AL:Alabama AK:Alaska AZ:Arizona AR:Arkansas CA:California CO:Colorado CT:Connecticut DE:Delaware FL:Florida GA:Georgia "
    "HI:Hawaii ID:Idaho IL:Illinois IN:Indiana IA:Iowa KS:Kansas KY:Kentucky LA:Louisiana ME:Maine MD:Maryland "
    "MA:Massachusetts MI:Michigan MN:Minnesota MS:Mississippi MO:Missouri MT:Montana NE:Nebraska NV:Nevada NH:New_Hampshire "
    "NJ:New_Jersey NM:New_Mexico NY:New_York NC:North_Carolina ND:North_Dakota OH:Ohio OK:Oklahoma OR:Oregon PA:Pennsylvania "
    "RI:Rhode_Island SC:South_Carolina SD:South_Dakota TN:Tennessee TX:Texas UT:Utah VT:Vermont VA:Virginia WA:Washington "
    "WV:West_Virginia WI:Wisconsin WY:Wyoming DC:Washington_DC PR:Puerto_Rico GU:Guam VI:Virgin_Islands AS:American_Samoa "
    "MP:Northern_Mariana_Islands").split())


def get(url):
    """Bytes, or None when the page does not exist."""
    return uf.fetch(url)


def iso(us):
    return dt.datetime.strptime(us, "%m/%d/%Y").date().isoformat()


def days(a, b):
    return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days


def dotted(name):
    name = re.sub(r"\b(Hon|Mr|Mrs|Ms|Dr)\b\.?", "", name)
    return re.sub(r" ([A-Z]) ", r" \1. ", re.sub(r"\s+", " ", name).strip())


def read_pdf(data):
    """The rows of one electronic report, or None if any part of it does not add up."""
    import pdfplumber
    rows, tags, edge = [], 0, None
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for page in pdf.pages:
            words = page.extract_words(extra_attrs=["size"], keep_blank_chars=False)
            head = {w["text"]: w for w in reversed(words) if 9.2 < w["size"] < 9.6}
            if {"Owner", "Asset", "Transaction", "Notification", "Amount", "Cap."} <= head.keys():
                edge = [head[k]["x0"] - 3 for k in ("Owner", "Asset", "Transaction", "Date", "Notification", "Amount", "Cap.")]
                edge[3] = min(w["x0"] for w in words if w["text"] == "Date" and 9.2 < w["size"] < 9.6) - 3
                top = head["Asset"]["top"]
            else:
                top = 0
            if edge is None:
                continue
            end = min((w["top"] for w in words if w["text"] == "*" and w["x0"] < edge[0]), default=None)     # the note that closes the table
            gone = [w["top"] for a, b, w in zip(words, words[1:], words[2:]) if w["text"] == "Deleted" and 8.3 < w["size"] < 8.8
                    and a["text"].startswith("F\0") and b["text"].startswith("S\0")]        # "Filing Status: Deleted"
            lines = collections.defaultdict(list)
            for w in words:
                if top + 5 < w["top"] < (end or 9e9) and 8.8 < w["size"] < 9.15:      # table text; the notes under a row are smaller
                    lines[round(w["top"])].append(w)
            for y in sorted([*lines, *gone]):
                if y in gone:
                    rows[-1]["deleted"] = True
                    continue
                line = sorted(lines[y], key=lambda w: w["x0"])
                cell = collections.defaultdict(list)
                for w in line:
                    cell[bisect.bisect_right(edge, w["x0"])].append(w["text"])
                if re.fullmatch(r"\d\d/\d\d/\d{4}", " ".join(cell[4])):
                    rows.append(collections.defaultdict(list))
                if rows:
                    for k, v in cell.items():
                        rows[-1][k] += v
            if end is not None:
                break
    out = []
    for r in rows:
        if r.pop("deleted", False):
            continue
        owner, asset, kind, day, _, size = (" ".join(r[k]) for k in range(1, 7))
        tag = re.search(r"\[([A-Z]{2})\]", asset)
        low = re.match(r"\$([\d,]+)", size)
        low = int(low[1].replace(",", "")) if low else 1_000_001 if "Over $1,000,000" in size else None
        side = {"P": "buy", "S": "sell", "S (partial)": "sell", "E": "swap"}.get(kind)
        if not tag or not low or not side or owner not in ("", "SP", "DC", "JT") or len(re.findall(r"\[[A-Z]{2}\]", asset)) != 1:
            return None
        low = 1_001 if low == 1_000 and "-" in size else low          # a few people write exact amounts instead of a range
        name = asset[:tag.start()].strip()
        ticker = re.search(r"\(([A-Z][A-Z0-9.\-/]{0,6})\)$", name)
        out.append([ticker[1].replace(".", "-").replace("/", "-") if ticker and tag[1] == "ST" else "",
                    re.sub(r"\s*\([^()]*\)$", "", name) if ticker else name, side, iso(day),
                    MIDS[bisect.bisect_right(LOWS, low) - 1], owner])
    return out if rows else None


def house(today):
    """All House trade reports of the last 12 months."""
    start = (today - dt.timedelta(YEAR)).isoformat()
    old = json.load(open(READ)) if os.path.exists(READ) else {}
    done = old.get("reports", {}) if old.get("reader") == READER else {}
    listed = {}
    for year in range(int(start[:4]), today.year + 1):
        body = get(f"{CLERK}financial-pdfs/{year}FD.zip")
        if body is None:
            if year == today.year and today.month == 1:            # the new year's file appears with its first report
                continue
            raise SystemExit(f"The House index for {year} is missing.")
        for x in ET.fromstring(zipfile.ZipFile(io.BytesIO(body)).read(f"{year}FD.xml")):
            m = {c.tag: (c.text or "").strip() for c in x}
            if m.get("FilingType") != "P" or not m.get("DocID"):
                continue
            try:
                m["pub"] = iso(m["FilingDate"])
            except (KeyError, ValueError):                         # a wrong date in the index: left out until it is corrected
                continue
            if start <= m["pub"] <= today.isoformat():
                listed[m["DocID"]] = {**m, "url": f"{CLERK}ptr-pdfs/{year}/{m['DocID']}.pdf"}
    if len(listed) < .8 * len(old.get("reports", {})) and not ACCEPT:
        raise SystemExit(f"The House index lists only {len(listed)} reports.")

    later = set()

    def one(doc):
        if not doc.startswith("2"):                                # other numbers are scans of paper forms
            return doc, None
        try:
            body = get(listed[doc]["url"]) or b""
        except SystemExit:
            body = b""
        if not body.startswith(b"%PDF") or b"%%EOF" not in body[-2048:]:
            later.add(doc)                                         # not there yet, or cut off: the next run tries again
            return doc, None
        try:
            return doc, read_pdf(body)
        except Exception as e:                                     # one odd PDF must not stop the feed
            print(f"{doc}: {type(e).__name__} {e}", file=sys.stderr)
            return doc, None
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        done.update(pool.map(one, [d for d in listed if d not in done]))
    done = {d: done[d] for d in sorted(listed)}
    uf.write(READ, {"reader": READER, "reports": {d: r for d, r in done.items() if d not in later}})
    if later:
        print(len(later), "House reports could not be downloaded yet")
    for doc, m in listed.items():
        yield {"id": doc, "key": f"{m['StateDst'][:2]} {m['Last']}".lower(), "who": dotted(f"{m['First']} {m['Last']}"), "office": "House", "seat": m["StateDst"],
               "role": "House, " + STATES.get(m["StateDst"][:2], m["StateDst"]).replace("_", " "), "pub": m["pub"],
               "url": m["url"], "unread": done[doc] is None, "rows": [[uf.RENAMED.get(t, t), *x] for t, *x in done[doc] or []]}


def executive(today):
    """Trade reports (Form 278-T) of the president, the cabinet and other senior officials."""
    groups = collections.defaultdict(list)
    for r in uf.load_trades(None):
        if r["source_kind"] == "278-T":
            groups[r["official_name"], r["source_filing_url"]].append(r)
    for (name, url), rs in groups.items():
        last, _, first = name.partition(", ")
        title, agency = rs[0]["official_title"], rs[0]["agency"]
        boss = name.startswith("Trump, Donald J")
        full = title if len(title) > 22 or "Secretary of" in title or title == "Attorney General" else f"{title}, {agency}"
        yield {"id": re.search(r"Index/([0-9A-F]{32})", url)[1], "key": name.lower(), "who": "Donald Trump" if boss else dotted(f"{first} {last}"),
               "office": "President" if boss else "Cabinet", "role": "President" if boss else full, "pub": rs[0]["pub"],
               "url": uf.urllib.parse.quote(url, safe=":/$%+()"), "unread": False,
               "rows": [[r["t"], r["description"], "buy" if r["type"] == "Purchase" else "sell" if r["type"].startswith("Sale") else "swap",
                         r["date"], r["mid"], ""] for r in rs]}


def stocks(report, names):
    """One entry per stock and side: the largest trade, or the latest of equals."""
    best = {}
    for t, _, side, day, mid, owner in report["rows"]:
        if not t or side == "swap" or mid <= 0:
            continue
        day = day if day and day <= report["pub"] else ""
        b = best.setdefault((t, side), [t, names[t], side, day, mid, owner])
        if (mid, day) > (b[4], b[3]):
            b[3:6] = [day, mid, owner]                          # whose trade it was belongs to that trade
    return sorted(best.values(), key=lambda x: (x[2], -x[4], x[0]))


def since_public(trades, entry, prices, cal):
    """Equal parts of every stock bought, from the first open after the report to the latest price, against the S&P 500.
    Dividends count, as in update_feed.score, so that both give the same figure for the same days."""
    if entry >= len(cal):
        return None

    def change(t):
        days = (prices.get(t) or {}).get("d")
        a = next((d for d in days if d[0] == cal[entry]), None) if days and days[-1][0] == cal[-1] else None
        return 100 * (days[-1][3] / (a[1] * a[3] / a[2]) - 1) if a else None
    gains = [g for t, _, side, *_ in trades if side == "buy" and (g := change(t)) is not None]
    if not gains:
        return None
    return {"gain": round(sum(gains) / len(gains), 2), "market": round(change("SPY"), 2), "n": len(gains), "to": cal[-1]}


def collect(today, last, start, since):
    """All fresh reports, and the offices whose source failed and whose last published part stays."""
    reports, kept = [], set()
    for source, offices in ((house, {"House"}), (executive, {"President", "Cabinet"})):
        try:
            new = [r for r in source(today) if start <= r["pub"] <= today.isoformat()]
            ids = {r["id"] for r in new}
            before = {r["id"] for r in last["reports"] if r["office"] in offices and r["pub"] >= since}
            if len(before - ids) > max(2, .1 * len(before)) and not ACCEPT:
                raise ValueError(f"{len(before - ids)} of {len(before)} published reports are gone")
            if not new or len(new) < .8 * sum(p["n"] for p in last["people"] if p["office"] in offices and p["last"] >= start) and not ACCEPT:
                raise ValueError(f"only {len(new)} reports")
            reports += new
        except (SystemExit, Exception) as e:
            uf.warn(f"{source.__name__.capitalize()} reports not refreshed: {type(e).__name__} {e}")
            kept |= offices
    if not reports:
        raise SystemExit("No source answered; reports.json was left unchanged.")
    return reports, kept


def main(today=None):
    today = today or dt.datetime.now(dt.timezone.utc).date()
    with open(os.path.join(HERE, "feed.json")) as f:
        base = json.load(f)
    with open(os.path.join(HERE, "reports.json")) as f:            # the last published feed
        last = json.load(f)
    since = (today - dt.timedelta(WINDOW)).isoformat()
    start = (today - dt.timedelta(YEAR)).isoformat()
    reports, kept = collect(today, last, start, since)
    for r in reports:
        lags = [days(d, r["pub"]) for *_, d, _, _ in r["rows"] if d and 0 <= days(d, r["pub"]) < 3650]
        r["lag"], r["lags"] = (int(st.median(lags) + .5), [min(lags), max(lags)]) if lags else (None, None)
    reports.sort(key=lambda r: (r["pub"], r["id"]), reverse=True)

    shown = [r for r in reports if r["pub"] >= since]
    stays = [r for r in last["reports"] if r["office"] in kept and r["pub"] >= since]
    votes = collections.defaultdict(collections.Counter)
    for r in reports:
        for t, n, *_ in r["rows"]:
            if t:
                votes[t][n] += 1 if n.isupper() else 1000
    for r in stays:
        for t, n, *_ in r["trades"]:
            votes[t][n] += 1
    try:
        prices = uf.load_prices({x[0] for r in shown for x in r["rows"] if x[0]} | {x[0] for r in stays for x in r["trades"]} | {"SPY"}, 0.12)
        cal = [d[0] for d in prices["SPY"]["d"]]
    except (SystemExit, Exception) as e:
        uf.warn(f"Prices not refreshed: {type(e).__name__} {e}")
        prices, cal = {}, []
    was = {r["id"]: r for r in last["reports"]}                    # its prices fill the gaps
    known_names = {x[0]: x[1] for r in last["reports"] for x in r["trades"]} if not prices else {}
    names = {t: ((prices.get(t) or {}).get("name") or known_names.get(t) or v.most_common(1)[0][0])[:48] for t, v in votes.items()}
    opens = {t: {d[0]: d[1] for d in v["d"]} for t, v in prices.items()}

    people = collections.OrderedDict()
    taken = {}                                                     # name -> key: the app tells people apart by name
    for r in reports:
        if r["key"] not in people:
            other = taken.setdefault(r["who"], r["key"])
            if other != r["key"] and r["office"] == people[other]["office"] == "House":        # namesakes from two states
                r["who"] += f" ({r['seat'][:2]})"
                taken[r["who"]] = r["key"]
            else:                                                  # one person who changed office
                r["key"] = other
        p = people.setdefault(r["key"], {"who": r["who"], "role": r["role"], "office": r["office"], "n": 0, "last": r["pub"], "lags": [], "seat": r.get("seat")})
        p["n"] += 1
        if r["lag"] is not None:
            p["lags"].append(r["lag"])
    out = []
    for r in [*shown, *stays]:
        i, before, fresh = bisect.bisect_right(cal, r["pub"]), was.get(r["id"], {"trades": [], "since": None}), "rows" in r
        paid = {(x[0], x[2]): x[6] for x in before["trades"]}
        trades = [[*x, (round(o, 2) if i < len(cal) and (o := opens.get(x[0], {}).get(cal[i])) else None) or paid.get((x[0], x[2])) or None]
                  for x in (stocks(r, names) if fresh else [x[:6] for x in r["trades"]])]
        gains = since_public(trades, i, prices, cal) or before["since"]
        if not fresh:
            out.append({**r, "trades": trades, "since": gains})
            continue
        out.append({"id": r["id"], "who": people[r["key"]]["who"], "role": r["role"], "office": r["office"], "pub": r["pub"], "url": r["url"],
                    "unread": r["unread"], "lag": r["lag"], "lags": r["lags"], "other": sum(not x[0] or x[2] == "swap" for x in r["rows"]), "trades": trades,
                    "since": gains})
    out.sort(key=lambda r: (r["pub"], r["id"]), reverse=True)
    traders = collections.defaultdict(set)
    for r in out:
        for t in r["trades"]:
            traders[t[0]].add(r["who"])
    known = details.load({t: names[t] for t in sorted(traders, key=lambda t: (-len(traders[t]), t)) if len(traders[t]) >= 3}, today,
                         int(os.environ.get("LOOKUPS", 25)))
    for p in people.values():
        seat = p.pop("seat")
        if seat and (m := details.find(known["members"], seat, p["who"].split(" (")[0])):
            p.update(photo=m["photo"], party=m["party"], on=m["on"])
    lobby = {t: [k["year"], *k["found"]] for t, k in sorted(known["lobbying"].items()) if t in traders and k["found"]}
    same = [p for p in last["people"] if p["office"] in kept and p["last"] >= start and p["who"] not in taken]
    carried = sum(p["n"] for p in same)
    typical = {}
    for o in ("House", "Cabinet", "President"):
        lags = [r["lag"] for r in reports if r["office"] == o and r["lag"] is not None]
        typical[o] = int(st.median(lags) + .5) if lags else last["typical"][o]
    listed = [{**{k: v for k, v in p.items() if k != "lags"}, "lag": int(st.median(p["lags"]) + .5) if p["lags"] else None} for p in people.values()]
    feed = {"version": 2, "generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "since": since,
            "year": (today - dt.timedelta(YEAR // 2)).year,        # the year most of the last 12 months lies in
            "total": len(reports) + carried,
            "readable": sum(r["lag"] is not None for r in reports) + round(carried * last["readable"] / last["total"]),
            "typical": typical, "people": sorted([*listed, *same], key=lambda p: p["last"], reverse=True),
            "lobbying": lobby, "scores": base["scores"], "history": base["history"], "reports": out}
    if len(out) < 40 or feed["readable"] < .7 * feed["total"]:
        raise SystemExit("Result looks incomplete; reports.json was left unchanged.")
    uf.write(OUT, feed)
    print(feed["total"], "reports,", feed["readable"], "readable,", len(feed["people"]), "people; typical delay", feed["typical"])
    print(len(out), "since", since, "with", sum(len(r["trades"]) for r in out), "stocks")


if __name__ == "__main__":
    main()
