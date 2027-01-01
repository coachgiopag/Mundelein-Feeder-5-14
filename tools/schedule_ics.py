"""Build calendar feeds (docs/cal/*.ics) from docs/assets/schedule.json.

One feed per team (b4r.ics = 4th grade boys Red, g6b.ics = 6th grade girls Black, b8.ics = 8th grade boys,
...) plus all.ics. 8th grade has one boys team and one girls team, no Red/Black.
Families subscribe from mundyball.com/schedule, so their calendars pick up changes on their own.
Run by seo.py; can also be run directly: python3 tools/schedule_ics.py
"""
import datetime, hashlib, json, os, re
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
DOCS = os.path.join(HERE, "..", "docs")
CT = ZoneInfo("America/Chicago")
GRADES = ["4", "5", "6", "7", "8"]
ARRIVE_EARLY_MIN = 30  # game calendar entries start this many minutes before tip-off
ORD = {"4": "4th", "5": "5th", "6": "6th", "7": "7th", "8": "8th"}


def expand(codes):
    """'B6' -> {B6R, B6B}; '6' -> all four 6th grade teams; '*' -> every team."""
    out = set()
    for c in (codes or "*").split():
        gs = [c[0]] if c[:1] in ("B", "G") else ["B", "G"]
        c = c[1:] if c[:1] in ("B", "G") else c
        gr = [c[0]] if c[:1] in GRADES else GRADES
        c = c[1:] if c[:1] in GRADES else c
        cs = [c] if c in ("R", "B") else ["R", "B"]
        out |= {g + n + ('' if n == '8' else k) for g in gs for n in gr for k in cs}  # 8th grade: one team, no Red/Black
    return out


def parse_range(day, text):
    a, b = re.split(r"\s*[–-]\s*", text.replace("*", "").strip())
    mb = re.search(r"(AM|PM)", b, re.I)
    if not re.search(r"(AM|PM)", a, re.I):
        a += " " + mb.group(1)

    def at(t):
        h, m, ap = re.match(r"(\d{1,2}):(\d{2})\s*(AM|PM)", t.strip(), re.I).groups()
        h = int(h) % 12 + (12 if ap.upper() == "PM" else 0)
        return datetime.datetime.combine(day, datetime.time(h, int(m)), CT)

    return at(a), at(b)


def esc(s):
    return s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def fold(line):
    b = line.encode("utf-8")
    if len(b) <= 74:
        return line
    parts, cur = [], b""
    for ch in line:
        e = ch.encode("utf-8")
        if len(cur) + len(e) > 74:
            parts.append(cur.decode("utf-8"))
            cur = b" "
        cur += e
    parts.append(cur.decode("utf-8"))
    return "\r\n".join(parts)


def utc(d):
    return d.astimezone(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def team_name(code):
    name = "%s Grade %s" % (ORD[code[1]], "Boys" if code[0] == "B" else "Girls")
    return name if len(code) == 2 else name + (" Red" if code[2] == "R" else " Black")


def stamp_updated():
    """Keep "updated" (shown as "Times last updated") current: when anything in the schedule changes,
    set it to today's date in Central Time. Only those two lines of schedule.json are rewritten."""
    path = os.path.join(DOCS, "assets", "schedule.json")
    src = open(path, encoding="utf-8").read()
    data = json.loads(src)
    body = {k: v for k, v in data.items() if k not in ("_help", "updated", "_hash")}
    h = hashlib.sha1(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]
    if data.get("_hash") != h:
        today = datetime.datetime.now(CT).date().isoformat()
        src = re.sub(r'\n  "updated": "[^"]*",\n  "_hash": "[^"]*",', "", src)
        src = src.replace('\n  "location":', '\n  "updated": "%s",\n  "_hash": "%s",\n  "location":' % (today, h), 1)
        data = json.loads(src)
        assert data["updated"] == today
        open(path, "w", encoding="utf-8").write(src)
    return data


def build():
    data = stamp_updated()
    loc = data["location"]
    events = []  # (teams, vevent lines)
    for s in data["sessions"]:
        day = datetime.date.fromisoformat(s["date"])
        for slot in s.get("slots") or []:
            time, who, codes = slot[0], slot[1], slot[2]
            if not codes:  # period not assigned to a team yet
                continue
            kind = slot[3] if len(slot) > 3 else "Practice"
            status = (slot[5] if len(slot) > 5 and slot[5] else "") or s.get("status", "")
            gym = slot[4] if len(slot) > 4 and slot[4] else s["gym"]
            start, end = parse_range(day, time)
            uid = hashlib.sha1(("%s|%s|%s|%s" % (s["date"], time, who, s["gym"])).encode()).hexdigest()[:20] + "@mundyball.com"
            lines = [
                "BEGIN:VEVENT",
                "UID:" + uid,
                "DTSTAMP:" + utc(start),
                "DTSTART:" + utc(start),
                "DTEND:" + utc(end),
                "SUMMARY:" + esc("Jr. Mustangs %s: %s" % (kind, who) + (" (%s)" % status if status else "")),
                "STATUS:" + ("TENTATIVE" if status.lower() == "tentative" else "CONFIRMED"),
                "LOCATION:" + esc("%s, %s" % (gym, loc)),
                "DESCRIPTION:" + esc("%s · %s\nTimes and gyms may change: https://www.mundyball.com/schedule" % (gym, who)),
                "URL:https://www.mundyball.com/schedule",
                "END:VEVENT",
            ]
            events.append((expand(codes), lines))

    for tn in data.get("tournaments") or []:  # all-day, possibly several days
        d0 = datetime.date.fromisoformat(tn["start"])
        d1 = datetime.date.fromisoformat(tn.get("end") or tn["start"]) + datetime.timedelta(days=1)
        uid = hashlib.sha1(("tourney|%s|%s" % (tn["start"], tn["name"])).encode()).hexdigest()[:20] + "@mundyball.com"
        desc = " · ".join(x for x in (tn.get("games"), tn.get("times") or "Times TBD") if x) + "\n"
        tt = tn.get("teamTimes") or {}
        desc += "\n".join(team_name(c) + ((" · " + tt[c]) if tt.get(c) else "") for c in sorted(expand(tn["team"]), key=lambda c: (c[0], c[1], c[2:] != "R")))
        desc += "".join("\n" + n for n in tn.get("notes") or [])
        if data.get("gameNote"):
            desc += "\n" + data["gameNote"].replace("for your game", "for your first game")
        desc += "\nTimes may change: https://www.mundyball.com/schedule"
        events.append((expand(tn["team"]), [
            "BEGIN:VEVENT", "UID:" + uid, "DTSTAMP:" + d0.strftime("%Y%m%dT120000Z"),
            "DTSTART;VALUE=DATE:" + d0.strftime("%Y%m%d"), "DTEND;VALUE=DATE:" + d1.strftime("%Y%m%d"),
            "SUMMARY:" + esc("Jr. Mustangs Tournament: %s (%s)" % (tn["name"], tn.get("games", "games TBD")) + (" (%s)" % tn["status"] if tn.get("status") else "")),
            "STATUS:" + ("TENTATIVE" if tn.get("status", "").lower() == "tentative" else "CONFIRMED"),
            "LOCATION:" + esc(tn["location"]),
            "DESCRIPTION:" + esc(desc),
            "TRANSP:TRANSPARENT",
            "URL:https://www.mundyball.com/schedule", "END:VEVENT"]))

    for g in data.get("games") or []:  # calendar entry starts 30 min before tip-off (arrival) and runs to 1 hour after tip-off
        day = datetime.date.fromisoformat(g["date"])
        tip, _ = parse_range(day, g["time"] + "–" + g["time"])
        start = tip - datetime.timedelta(minutes=ARRIVE_EARLY_MIN)
        end = tip + datetime.timedelta(hours=1)
        arrive = start.strftime("%-I:%M %p")
        away = not g.get("gym") or g["gym"].lower() == "away"
        title = "%s %s %s" % (g["who"], "at" if away and not g.get("neutral") else "vs", g["opponent"])  # neutral: tournament game at a third site
        where = (g.get("location") or g["opponent"]) if away else "%s, %s" % (g["gym"], loc)
        uid = hashlib.sha1(("game|%s|%s|%s" % (g["date"], g["team"], g["opponent"])).encode()).hexdigest()[:20] + "@mundyball.com"
        events.append((expand(g["team"]), [
            "BEGIN:VEVENT", "UID:" + uid, "DTSTAMP:" + utc(start), "DTSTART:" + utc(start), "DTEND:" + utc(end),
            "SUMMARY:" + esc("Jr. Mustangs Game: " + title + " · tip-off " + g["time"] + (" (%s)" % g["status"] if g.get("status") else "")),
            "STATUS:" + ("TENTATIVE" if g.get("status", "").lower() == "tentative" else "CONFIRMED"),
            "LOCATION:" + esc(where),
            "DESCRIPTION:" + esc("%s%s · Arrive by %s · Tip-off %s\n%sTimes and gyms may change: https://www.mundyball.com/schedule" % ("Away · " if away else "", where, arrive, g["time"], "".join(n + "\n" for n in g.get("notes") or []) + ((data.get("gameNote") + "\n") if data.get("gameNote") else ""))),
            "URL:https://www.mundyball.com/schedule", "END:VEVENT"]))

    for e in data.get("events") or []:  # "6:00 PM" (shown as 1 hour), "6:00–7:00 PM", or no time ("Time TBD") = all-day
        day = datetime.date.fromisoformat(e["date"])
        uid = hashlib.sha1(("event|%s|%s|%s" % (e["date"], e.get("team", "*"), e["title"])).encode()).hexdigest()[:20] + "@mundyball.com"
        where = e.get("location") or (("%s, %s" % (e["gym"], loc)) if e.get("gym") else loc)
        desc = "".join(n + "\n" for n in e.get("notes") or []) + "Times and places may change: https://www.mundyball.com/schedule"
        if re.search(r"\d", e["time"]):
            tm = e["time"] if re.search(r"[–-]", e["time"]) else e["time"] + "–" + e["time"]
            start, end = parse_range(day, tm)
            if end <= start:
                end = start + datetime.timedelta(hours=1)
            when = ["DTSTAMP:" + utc(start), "DTSTART:" + utc(start), "DTEND:" + utc(end)]
        else:
            when = ["DTSTAMP:" + day.strftime("%Y%m%dT120000Z"), "DTSTART;VALUE=DATE:" + day.strftime("%Y%m%d"),
                    "DTEND;VALUE=DATE:" + (day + datetime.timedelta(days=1)).strftime("%Y%m%d"), "TRANSP:TRANSPARENT"]
        events.append((expand(e.get("team", "*")), [
            "BEGIN:VEVENT", "UID:" + uid] + when + [
            "SUMMARY:" + esc("Jr. Mustangs: " + e["title"] + (" (%s)" % e["status"] if e.get("status") else "")),
            "STATUS:" + ("TENTATIVE" if e.get("status", "").lower() == "tentative" else "CONFIRMED"),
            "LOCATION:" + esc(where),
            "DESCRIPTION:" + esc(desc),
            "URL:https://www.mundyball.com/schedule", "END:VEVENT"]))

    # Change tracking, so subscribed calendars (Google, Apple, Outlook) see an edited event as changed:
    # each event keeps a SEQUENCE that goes up, and a new LAST-MODIFIED/DTSTAMP, whenever its content changes.
    state_path = os.path.join(HERE, "ics_state.json")
    try:
        with open(state_path, encoding="utf-8") as f:
            state = json.load(f)
    except (OSError, ValueError):
        state = {}
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    new_state = {}
    for k, (tset, lines) in enumerate(events):
        uid = next(l[4:] for l in lines if l.startswith("UID:"))
        body = [l for l in lines if not l.startswith("DTSTAMP")]
        h = hashlib.sha1("\n".join(body).encode()).hexdigest()[:16]
        prev = state.get(uid)
        if prev and prev.get("h") == h:
            rec = prev
        elif prev:
            rec = {"h": h, "seq": prev.get("seq", 0) + 1, "mod": now}
        else:
            rec = {"h": h, "seq": 0, "mod": now}
        new_state[uid] = rec
        out_lines = []
        for l in body:
            out_lines.append(l)
            if l.startswith("UID:"):
                out_lines += ["DTSTAMP:" + rec["mod"], "LAST-MODIFIED:" + rec["mod"], "SEQUENCE:%d" % rec["seq"]]
        events[k] = (tset, out_lines)
    if new_state != state:
        with open(state_path, "w", encoding="utf-8") as f:
            json.dump(new_state, f, indent=0, sort_keys=True)

    outdir = os.path.join(DOCS, "cal")
    os.makedirs(outdir, exist_ok=True)
    for old in os.listdir(outdir):  # drop feeds for teams that no longer exist
        if old.endswith(".ics"):
            os.remove(os.path.join(outdir, old))
    teams = sorted({g + n + ("" if n == "8" else k) for g in "BG" for n in GRADES for k in "RB"})
    feeds = {t.lower(): ("Jr. Mustangs · " + team_name(t), {t}) for t in teams}
    feeds["all"] = ("Jr. Mustangs · All Teams", set(teams))
    for slug, (name, want) in feeds.items():
        out = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//MundyBall//Schedule//EN", "CALSCALE:GREGORIAN",
               "METHOD:PUBLISH", "X-WR-CALNAME:" + esc(name), "X-WR-TIMEZONE:America/Chicago",
               "REFRESH-INTERVAL;VALUE=DURATION:PT6H", "X-PUBLISHED-TTL:PT6H"]
        for tset, lines in events:
            if tset & want:
                out += lines
        out.append("END:VCALENDAR")
        with open(os.path.join(outdir, slug + ".ics"), "w", encoding="utf-8", newline="") as f:
            f.write("\r\n".join(fold(l) for l in out) + "\r\n")
    return len(feeds), len(events)


if __name__ == "__main__":
    n, e = build()
    print("calendar feeds: %d files, %d events" % (n, e))
