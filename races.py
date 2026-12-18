"""Next race, from your calendar and from dated goals. Read-only.

Typing just "race" in Agammemnon or Pepper shows it. No AI involved,
so the answer cannot be made up: it is whatever your calendar and
goals say.
"""
import datetime as dt
import re
import goals

WORDS = re.compile(
    r"\b(race|marathon|half[ -]?marathon|ultra|trail|triathlon|ironman|"
    r"70\.3|duathlon|gran ?fondo|(5|10|21|42)\s?k(m)?)\b", re.I)
ASK = {"race", "races", "next race", "next races", "my race",
       "my races", "/race", "/races"}
PREFIX = re.compile(r"^\[[ABCD]\]\s*")


def is_ask(text):
    return re.sub(r"[^\w/ ]", "", (text or "").lower()).strip() in ASK


def _start(e):
    s = e["start"].get("dateTime") or e["start"].get("date")
    if "T" in s:
        return dt.datetime.fromisoformat(s).replace(tzinfo=None)
    return dt.datetime.combine(dt.date.fromisoformat(s), dt.time.min)


def is_race_event(e):
    p = e.get("extendedProperties", {}).get("private", {})
    if p.get("jarvis") == "1":                 # Pepper's own: its label wins
        return p.get("kind") == "race"
    return bool(WORDS.search(e.get("summary") or ""))


def calendar_races(days=730):
    import google_read
    from googleapiclient.discovery import build
    now = dt.datetime.now().astimezone()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    api = build("calendar", "v3", credentials=google_read.creds())
    items = api.events().list(
        calendarId="primary", singleEvents=True, orderBy="startTime",
        timeMin=start.isoformat(),
        timeMax=(start + dt.timedelta(days=days)).isoformat(),
        maxResults=250).execute().get("items", [])
    return [(_start(e), PREFIX.sub("", e.get("summary") or "Race"),
             "calendar") for e in items if is_race_event(e)]


def goal_races():
    out = []
    for g in goals.load():
        if g["date"] and WORDS.search(g["title"]):
            d = dt.date.fromisoformat(g["date"])
            if d >= dt.date.today():
                out.append((dt.datetime.combine(d, dt.time.min),
                            g["title"], "goal"))
    return out


def upcoming(cal=None):
    found = (calendar_races() if cal is None else cal) + goal_races()
    found.sort(key=lambda r: r[0])
    out, seen = [], set()
    for when, title, src in found:
        k = (when.date(), re.sub(r"\W", "", title.lower()))
        if k not in seen:
            seen.add(k)
            out.append((when, title, src))
    return out


def _line(r):
    when, title, src = r
    n = (when.date() - dt.date.today()).days
    rel = "today" if n == 0 else "tomorrow" if n == 1 else f"in {n} days"
    t = "" if when.time() == dt.time.min else f" {when:%H:%M}"
    return f"{title} - {when:%a %Y-%m-%d}{t} ({rel}, from your {src})"


def next_races_text(n=3):
    note = ""
    try:
        cal = calendar_races()
    except Exception as e:                      # not signed in, offline...
        cal = []
        note = (f"\n(Could not read your calendar: "
                f"{(str(e) or type(e).__name__)[:80]}. Showing goals only.)")
    rs = upcoming(cal)[:n]
    if not rs:
        return ("No upcoming race found. Add one to Google Calendar with "
                "'race', 'marathon', 'triathlon' or similar in the title, "
                "give a goal a date in the Training tab, or tell Pepper: "
                "'add a half marathon on <date>'." + note)
    out = "Next race: " + _line(rs[0])
    if len(rs) > 1:
        out += "\nThen:\n" + "\n".join("  " + _line(r) for r in rs[1:])
    return out + note
