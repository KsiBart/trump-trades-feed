"""Stops a broken feed before it is published: compares the new files with the last commit.

Run: python3 -I check.py feed.json reports.json   (exit code 1 and the reasons when something is wrong)
ACCEPT_SMALLER=1 skips the comparison, for the day a source really removes reports.
"""
import datetime as dt, json, math, os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
SIDES = ("buy", "sell")


def whole(x):
    return isinstance(x, int) and not isinstance(x, bool)


def number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def day(x, today):
    return isinstance(x, str) and len(x) == 10 and dt.date.fromisoformat(x) <= today


def text(*xs):
    return all(isinstance(x, str) and x for x in xs)


def score(s):
    return all(whole(s[k]) for k in ("score", "typical", "low", "high", "filings", "buys")) and number(s["middle"]) and number(s["worst"])


def outcome(o):
    return (all(number(o[k]) for k in ("gain", "market", "others", "bestGain", "worstGain")) and whole(o["stocks"]) and whole(o["rose"])
            and text(o["best"], o["worst"]) and ("closed" not in o or whole(o["closed"])))


def shared(d, old, today):
    """What both files hold: the scores and past alerts of the president."""
    yield "generated", len(d["generated"]) == 20 and day(d["generated"][:10], today)
    yield "scores", all(set(old["scores"][g]) <= set(d["scores"][g]) for g in ("large", "small")) and all(score(s) for g in d["scores"].values() for s in g.values())
    yield "history", len(d["history"]) >= len(old["history"]) and all(text(h["published"], h["entry"]) and all(outcome(o) for g in h["groups"].values() for o in g.values()) for h in d["history"])


def feed(d, old, today):
    yield from shared(d, old, today)
    f = d["filings"]
    yield "version", d["version"] == old["version"]
    yield "filings: count, ids, order", len(f) >= len(old["filings"]) and len({x["id"] for x in f}) == len(f) and [x["published"] for x in f] == sorted((x["published"] for x in f), reverse=True)
    yield "filings: dates", all(day(x["published"], today) for x in f) and f[0]["published"] >= old["filings"][0]["published"]
    yield "filings: trades", all(x["trades"] and all(text(t["name"]) and whole(t["mid"]) and t["mid"] >= 0 and isinstance(t["buy"], bool) for t in x["trades"]) for x in f)
    yield "filings: prices", all(number(o) and o > 0 for x in f for o in x["opens"].values())
    yield "prices are not older", day(d["pricesThrough"], today) and d["pricesThrough"] >= old["pricesThrough"]


def reports(d, old, today):
    yield from shared(d, old, today)
    r, people = d["reports"], d["people"]
    names = [p["who"] for p in people]
    offices = ("House", "Cabinet", "President")
    yield "version, year, totals", d["version"] == old["version"] and whole(d["year"]) and today.year - 1 <= d["year"] <= today.year and 0 < d["readable"] <= d["total"]
    yield "typical", all(whole(d["typical"][o]) and d["typical"][o] > 0 for o in offices)
    yield "people: names, offices", len(set(names)) == len(names) and all(text(p["who"], p["role"]) and p["office"] in offices and whole(p["n"]) and p["n"] > 0
                                                                      and (p["lag"] is None or whole(p["lag"])) and day(p["last"], today) for p in people)
    yield "every office has people", {p["office"] for p in people} == set(offices)
    yield "reports: ids, order", len({x["id"] for x in r}) == len(r) and [x["pub"] for x in r] == sorted((x["pub"] for x in r), reverse=True)
    yield "reports: dates", all(day(x["pub"], today) and x["pub"] >= d["since"] for x in r)
    yield "reports: who", {x["who"] for x in r} <= set(names) and all(text(x["id"], x["role"]) and x["office"] in offices and x["url"].startswith("https://") for x in r)
    yield "reports: delays", all(isinstance(x["unread"], bool) and whole(x["other"]) and (x["lag"] is None) == (x["lags"] is None) and
                                 (x["lags"] is None or whole(x["lag"]) and len(x["lags"]) == 2 and all(whole(v) for v in x["lags"]) and 0 <= x["lags"][0] <= x["lag"] <= x["lags"][1]) for x in r)
    yield "reports: trades", all(len(t) == 7 and text(t[0], t[1]) and t[2] in SIDES and (t[3] == "" or day(t[3], today)) and whole(t[4]) and t[4] > 0
                                 and isinstance(t[5], str) and (t[6] is None or number(t[6]) and t[6] > 0) for x in r for t in x["trades"])
    yield "reports: since", all(s is None or number(s["gain"]) and number(s["market"]) and whole(s["n"]) and s["n"] > 0 and day(s["to"], today) for s in (x["since"] for x in r))
    yield "lobbying", all(len(v) == 4 and all(whole(x) for x in v[:3]) and all(isinstance(t, str) for t in v[3]) for v in d["lobbying"].values())
    if os.environ.get("ACCEPT_SMALLER"):
        return
    for o in offices:
        was, now = ({x["id"] for x in f["reports"] if x["office"] == o and x["pub"] >= d["since"]} for f in (old, d))
        yield f"{o}: {len(was - now)} of {len(was)} published reports are gone", len(was - now) <= max(2, .1 * len(was))
    yield "far fewer people", len(people) >= .8 * len(old["people"])
    yield "far fewer reports", d["total"] >= .8 * old["total"] and d["readable"] >= .8 * old["readable"]
    yield "far fewer companies with lobbying", len(d["lobbying"]) >= .6 * len(old["lobbying"])
    both = {x["id"] for x in r} & {x["id"] for x in old["reports"]}            # a report of today has no opening prices yet
    now, was = (sum(t[6] is not None for x in f["reports"] if x["id"] in both for t in x["trades"]) for f in (d, old))
    yield "far fewer opening prices", now >= .9 * was


def problems(name, new, old, today):
    out = []
    try:
        for what, fine in {"feed.json": feed, "reports.json": reports}[name](new, old, today):
            if not fine:
                out.append(what)
    except (KeyError, IndexError, TypeError, ValueError, AttributeError) as e:
        out.append(f"{type(e).__name__}: {e}")
    return out


if __name__ == "__main__":
    bad = False
    for name in sys.argv[1:]:
        old = json.loads(subprocess.run(["git", "show", f"HEAD:./{name}"], cwd=HERE, capture_output=True, check=True).stdout)
        with open(os.path.join(HERE, name), encoding="utf-8") as f:
            found = problems(name, json.load(f), old, dt.datetime.now(dt.timezone.utc).date())
        for p in found:
            print(f"::error::{name}: {p}")
        bad = bad or bool(found)
    sys.exit(bad)
