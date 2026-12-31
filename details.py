"""Adds who the House members are and how much companies spend on lobbying to reports.json.

Members: unitedstates/congress-legislators (public domain). Lobbying: LDA.gov, the public reports of the Lobbying Disclosure Act.
Everything read is kept in details.json, so a source that does not answer never stops the feed.
"""
import collections, datetime as dt, json, os, re, sys, time, unicodedata, urllib.parse
import update_feed as uf

FILE = os.path.join(uf.HERE, "details.json")
CONGRESS = "https://unitedstates.github.io/congress-legislators/"
LDA = "https://lda.gov/api/v1/filings/"
LONGEST = 300                                     # seconds of lookups in one run
PAUSE = 4.2                                       # LDA.gov allows 15 requests a minute without an account
AGAIN = 21                                        # days before a company is looked up again; reports are quarterly
CLIENTS = {"GOOGL": "Google LLC", "GOOG": "Google LLC", "META": "Meta Platforms", "BRK-B": "Berkshire Hathaway"}


def plain(name):
    return unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()


def members():
    """'GA06' and 'GA mcbath' -> photo id, party, committees and last name. A name two members of a state share is left out."""
    people, seats, names = (json.loads(uf.fetch(CONGRESS + f, 2, keep=True)) for f in
                            ("legislators-current.json", "committee-membership-current.json", "committees-current.json"))
    title = {c["thomas_id"]: re.sub(r"^House (Permanent Select )?Committee on (the )?", "", c["name"]) for c in names
             if re.match(r"House (Permanent Select )?Committee on ", c["name"])}          # not the temporary ones, whose names fill a page
    on = collections.defaultdict(list)
    for code, rows in seats.items():
        if code in title:                          # whole committees only, no subcommittees
            for m in rows:
                on[m["bioguide"]].append(title[code] + (" (chair)" if m.get("title", "").startswith("Chair") else ""))
    out = {}
    for p in people:
        t = p["terms"][-1]
        m = {"photo": p["id"]["bioguide"], "party": t["party"][0], "last": plain(p["name"]["last"]), "first": plain(p["name"]["first"]), "house": t["type"] == "rep", "on": sorted(on[p["id"]["bioguide"]])}
        if t["type"] == "rep":
            out[f"{t['state']}{t['district']:02d}"] = m
        name = f"{t['state']} {m['last']}"         # district numbers change, and House members move to the Senate
        out[name] = None if name in out else m
    return out


def merged(old, new):
    """The new list, plus members who left Congress: their reports stay in the feed for months."""
    if sum(k[2] != " " for k in new) < 400:
        raise ValueError("the list of members is not complete")
    before = {m["photo"]: m for m in old.values() if m}
    now = {m["photo"]: m for m in new.values() if m}
    if sum(bool(m["on"]) for m in now.values()) < .5 * sum(bool(m["on"]) for m in before.values()):    # each new Congress starts without committees
        for i, m in now.items():
            m["on"] = m["on"] or before.get(i, m)["on"]
    out = {**old, **new}
    for k in old.keys() & new.keys():
        if k[2] == " " and (not old[k] or not new[k] or old[k]["photo"] != new[k]["photo"]):
            out[k] = None                          # two people of one name and state
    return out


def find(known, seat, who):
    """The member who files from this seat, if the name fits."""
    m = known.get(seat)
    if m and plain(who).endswith(m["last"]):
        return m
    # A senator of the same name must share the first name too: a relative is not the same person.
    return next((m for k, m in known.items() if m and k[2] == " " and k[:2] == seat[:2] and plain(who).endswith(" " + m["last"])
                 and (m["house"] or plain(who)[:3] == m["first"][:3])), None)


def lobbying(name, ticker, year):
    """[dollars, latest quarter, up to three topics], or None when no report carries this company's name.
    A company that reports its own lobbying already includes what it pays outside firms, so the two are never added."""
    client = CLIENTS.get(ticker, name)
    words = re.sub(r"\b(Inc|Corp|Corporation|Company|Co|Ltd|plc|Holdings|Group|N\.V|S\.A)\b\.?|[(),]", " ", client.replace("The ", "")).split()
    url, rows = f"{LDA}?{urllib.parse.urlencode({'client_name': ' '.join(words), 'filing_year': year})}", []
    while url:
        if len(rows) >= 400:                       # a name so common that it is not one company
            return None
        page = json.loads(uf.fetch(url, 2))
        rows, url = rows + page["results"], page["next"]
        time.sleep(PAUSE)
    latest = {}
    for r in sorted(rows, key=lambda r: r["dt_posted"]):
        if uf.norm(r["client"]["name"]) == uf.norm(client) and r["filing_period"].endswith("quarter"):
            latest[r["registrant"]["id"], r["filing_period"]] = r           # a correction replaces the report it corrects
    quarters, topics = collections.defaultdict(lambda: [0, 0]), collections.Counter()
    for (_, q), r in latest.items():
        quarters[q][0] += float(r["expenses"] or 0)
        quarters[q][1] += float(r["income"] or 0)
        if r["income"] or r["expenses"]:
            topics.update({a["general_issue_code_display"] for a in r["lobbying_activities"]})
    order = ["first_quarter", "second_quarter", "third_quarter", "fourth_quarter"]
    total = round(sum(own or paid for own, paid in quarters.values()))
    if not total:
        return None
    return [total, max(order.index(q) for q in quarters if any(quarters[q])) + 1, [t for t, _ in topics.most_common(3)]]


def save(kept):
    uf.write(FILE, kept)


def load(companies, today, limit):
    """companies: ticker -> name, most traded first. Looks up at most `limit` of those that are missing or old."""
    kept = json.load(open(FILE)) if os.path.exists(FILE) else {"members": {}, "lobbying": {}}
    try:
        kept["members"] = merged(kept["members"], members())
    except (SystemExit, Exception) as e:
        uf.warn(f"Members not refreshed: {type(e).__name__} {e}")
    year = today.year if today > dt.date(today.year, 5, 1) else today.year - 1        # the first quarter is reported by April 20
    old = (today - dt.timedelta(AGAIN)).isoformat()
    due = [t for t in companies if (k := kept["lobbying"].get(t)) is None or k["read"] < old][:limit]
    start = time.monotonic()
    for t in due:
        if time.monotonic() - start > LONGEST:
            break
        try:
            was, found = kept["lobbying"].get(t), lobbying(companies[t], t, year)
            new = {"year": year, "found": found} if found or not was else was        # an empty answer erases nothing
            kept["lobbying"][t] = {**new, "read": today.isoformat()}
        except (SystemExit, Exception) as e:
            uf.warn(f"Lobbying stopped at {t}: {type(e).__name__} {e}")
            break
        save(kept)
    save(kept)
    return kept
