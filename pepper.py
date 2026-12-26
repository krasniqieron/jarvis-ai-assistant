"""Pepper: plans runs on your Google Calendar. Create, move, delete.

Safety design (the model is never trusted with write access):
  1. The local model only PROPOSES. It has no tools and cannot
     touch Google. Its output is parsed, validated and shown.
  2. Nothing is written until YOU approve each change.
  3. Pepper only creates, moves or deletes events that it
     created itself (tagged jarvis=1). Your other events are
     untouchable, even if you approve a bad proposal.
  4. Own token (pepper_token.json) with the narrow scope
     calendar.events. Mail and the read-only token are separate.
"""
import datetime as dt
import collections
import json
import re
import pathlib
import ollama
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
import goals
import races

MODEL = "qwen2.5:7b"
HOME = pathlib.Path.home() / ".jarvis"
SCOPES = ["https://www.googleapis.com/auth/calendar.events"]
TZ = "Europe/Paris"
TAG = {"jarvis": "1"}
# Events with these words are free time you may use, not conflicts.
PRIO = {"A": "highest", "B": "high", "C": "medium", "D": "low"}
COLOR = {"A": "11", "B": "6", "C": "5", "D": "8"}  # red, orange, yellow, grey
PREFIX = re.compile(r"^\[[ABCD]\]\s*")
FREE_WORDS = ("break", "lunch", "pause", "dejeuner", "déjeuner")
MAX_PER_BATCH = 10
MAX_HOURS = 6          # training sessions
MAX_RACE_HOURS = 18    # races (Ironman)

SCHEMA = {
    "type": "object",
    "properties": {"changes": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "action": {"enum": ["create", "move", "delete", "priority"]},
            "priority": {"enum": ["A", "B", "C", "D"]},
            "ref": {"type": "integer"},
            "title": {"type": "string"},
            "date": {"type": "string"},
            "start": {"type": "string"},
            "minutes": {"type": "integer"},
            "notes": {"type": "string"},
            "kind": {"enum": ["run", "race"]},
        },
        "required": ["action"]}},
        "clarify": {"type": "string"}},
    "required": ["changes"]}


Slot = collections.namedtuple('Slot', 'start end title prio id owned allday',
                              defaults=(False,))


def creds():
    tok = HOME / "pepper_token.json"
    c = None
    if tok.exists():
        c = Credentials.from_authorized_user_file(str(tok), SCOPES)
    if c and c.expired and c.refresh_token:
        try:
            c.refresh(Request())
        except RefreshError:
            c = None
    if not c or not c.valid:
        c = InstalledAppFlow.from_client_secrets_file(
            str(HOME / "client_secret.json"), SCOPES
        ).run_local_server(port=0)
    tok.write_text(c.to_json())
    return c


def api():
    return build("calendar", "v3", credentials=creds())


def my_events(days=120):
    """Only events Pepper made. Index them 1..n for the model."""
    now = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)
    items = api().events().list(
        calendarId="primary", singleEvents=True, orderBy="startTime",
        privateExtendedProperty="jarvis=1",
        timeMin=now.isoformat(),
        timeMax=(now + dt.timedelta(days=days)).isoformat(),
        maxResults=100).execute().get("items", [])
    return items


def _parse(x):
    return dt.datetime.fromisoformat(x).replace(tzinfo=None)


def _slots(items):
    out = []
    for e in items:
        pr = e.get("extendedProperties", {}).get("private", {})
        prio = pr["priority"] if pr.get("priority") in PRIO else None
        title = (e.get("summary") or "busy")[:60]
        if "dateTime" in e["start"] and "dateTime" in e["end"]:
            out.append(Slot(_parse(e["start"]["dateTime"]),
                            _parse(e["end"]["dateTime"]), title, prio,
                            e.get("id", ""), _owned(e)))
        elif "date" in e["start"] and "date" in e.get("end", {}):
            out.append(Slot(dt.datetime.combine(
                                dt.date.fromisoformat(e["start"]["date"]),
                                dt.time.min),
                            dt.datetime.combine(
                                dt.date.fromisoformat(e["end"]["date"]),
                                dt.time.min),
                            title, prio, e.get("id", ""), _owned(e), True))
    return out


def busy(days=21):
    """All events (yours and Pepper's). Titles only. Descriptions are
    never read."""
    now = dt.datetime.now(dt.timezone.utc)
    items = api().events().list(
        calendarId="primary", singleEvents=True, orderBy="startTime",
        timeMin=now.isoformat(),
        timeMax=(now + dt.timedelta(days=days)).isoformat(),
        maxResults=250).execute().get("items", [])
    return _slots(items)


def busy_between(first, last):
    """Events from local midnight of `first` to local midnight of `last`."""
    lo = dt.datetime.combine(first, dt.time.min).astimezone()
    hi = dt.datetime.combine(last, dt.time.min).astimezone()
    return _slots(api().events().list(
        calendarId="primary", singleEvents=True, orderBy="startTime",
        timeMin=lo.isoformat(), timeMax=hi.isoformat(),
        maxResults=250).execute().get("items", []))


def _extend_slots(changes, slots):
    """Plans beyond the 21-day lookahead get their own calendar window,
    so a race booked in March is still checked for double booking."""
    horizon = dt.datetime.now() + dt.timedelta(days=21)
    seen = {x.id for x in slots}
    for ch in changes:
        if ch["action"] in ("create", "move") and ch["when"] > horizon:
            d = ch["when"].date()
            for x in busy_between(d, d + dt.timedelta(days=15)):
                if x.id not in seen:
                    seen.add(x.id)
                    slots = slots + [x]
    return slots


def _busy_text(slots):
    return "\n".join(
        f"{x.start:%a %Y-%m-%d} all day {x.title}" if x.allday else
        f"{x.start:%a %Y-%m-%d %H:%M}-{x.end:%H:%M} {x.title}"
        for x in slots) or "nothing"


def conflicts(ch, slots):
    """Timed events that overlap a create/move."""
    if ch["action"] == "delete":
        return []
    a = ch["when"]
    b = a + dt.timedelta(minutes=ch.get("minutes") or 60)
    return [f"{x.start:%a %H:%M}-{x.end:%H:%M} {x.title}"
            for x in slots
            if x.start < b and x.end > a and x.id != ch.get("id")
            and not x.allday and not _free(x.title)]


def _free(title):
    return any(w in title.lower() for w in FREE_WORDS)


def find_slot(minutes, slots, exclude, extra, first_day, span=14,
              after=None):
    """Nearest free window (06:00-22:00, 30 min steps) that fits.
    Looks from `after` onward first (same day, then the next days), and
    only then earlier the same day."""
    need = dt.timedelta(minutes=minutes)
    now = dt.datetime.now()

    def free(t):
        e = t + need
        return (t > now
                and not any(x.start < e and x.end > t for x in slots
                            if x.id not in exclude and not x.allday
                            and not _free(x.title))
                and not any(p < e and q > t for p, q in extra))

    def scan(lo, hi):
        t = lo
        while t + need <= hi:
            if free(t):
                return t
            t += dt.timedelta(minutes=30)
        return None

    def day(d, h0=6, h1=22):
        return (dt.datetime.combine(d, dt.time(h0)),
                dt.datetime.combine(d, dt.time(h1)))

    start = after or dt.datetime.combine(first_day, dt.time(6))
    lo0, hi0 = day(first_day)
    if after:   # round up to the next half hour, never before 06:00
        step = (after.minute + 29) // 30 * 30
        lo0 = max(lo0, after.replace(minute=0, second=0, microsecond=0)
                  + dt.timedelta(minutes=step))
    r = scan(lo0, hi0)
    if r:
        return r
    for d in range(1, span):
        r = scan(*day(first_day + dt.timedelta(days=d)))
        if r:
            return r
    return scan(*day(first_day)) if after else None


def _iv(ch):
    a = ch["when"]
    return a, a + dt.timedelta(minutes=ch.get("minutes") or 60)


def recheck(changes, slots):
    """Overlaps with the calendar AND with each other in this request,
    plus the next free slot for anything that overlaps."""
    prim = [c for c in changes if c["action"] in ("create", "move")]
    for ch in prim:
        ch["conflicts"] = conflicts(ch, slots)
        a, b = _iv(ch)
        for o in prim:
            if o is not ch:
                x, y = _iv(o)
                if x < b and y > a:
                    ch["conflicts"].append(
                        f"same request: {o.get('title') or o.get('label')}"
                        f" {x:%a %H:%M}-{y:%H:%M}")
        ch["alt"] = None
        if ch["conflicts"]:
            ch["alt"] = find_slot(ch["minutes"], slots, {ch.get("id")},
                                  [_iv(o) for o in prim if o is not ch],
                                  a.date(), after=a)


def attach_suggestions(changes, slots):
    """Options for what is in the way. REPORT ONLY: every option is a
    separate change that needs your approval.
      - lower-priority Pepper session: suggest moving it to a free slot
      - any Pepper session: suggest deleting it
      - your own events: warning only (Pepper cannot touch them)"""
    for ch in changes:
        ch["suggested"], ch["clashes"] = [], []
        if ch["action"] not in ("create", "move"):
            continue
        a, b = _iv(ch)
        me = ch.get("priority")
        name = ch.get("title") or ch.get("label")
        if a < dt.datetime.now():
            ch["clashes"].append("This time has already passed.")
        for x in slots:
            if x.allday:
                if x.start.date() <= a.date() < x.end.date():
                    ch["clashes"].append(f"All-day event that day: {x.title}")
                continue
            if (x.id == ch.get("id") or _free(x.title)
                    or not (x.start < b and x.end > a)):
                continue
            nm = (f"[{x.prio or '-'}] {PREFIX.sub('', x.title)} "
                  f"({x.start:%a %H:%M}-{x.end:%H:%M})")
            lower = bool(me and x.prio and x.prio > me)
            higher = bool(me and x.prio and x.prio < me)
            if not x.owned:
                if lower:
                    ch["clashes"].append(
                        f"{nm} ranks lower, but Pepper did not create it "
                        f"and cannot move it.")
                elif higher:
                    ch["clashes"].append(
                        f"{nm} outranks this [{me}] session. "
                        f"Consider another time.")
                continue
            label = f"{x.start:%Y-%m-%d %H:%M} {nm.split(' (')[0]}"
            if lower:
                mins = int((x.end - x.start).total_seconds() // 60)
                new = find_slot(mins, slots, {x.id, ch.get("id")},
                                [(a, b)], a.date(), after=x.start)
                if new:
                    ch["clashes"].append(
                        f"{nm} ranks lower than this [{me}] session.")
                    ch["suggested"].append({
                        "action": "move", "id": x.id, "when": new,
                        "minutes": mins, "priority": x.prio,
                        "label": label, "conflicts": [], "suggested": [],
                        "clashes": [], "reason": f"makes room for {name}"})
                else:
                    ch["clashes"].append(
                        f"{nm} ranks lower, but no free slot was found "
                        f"within 14 days.")
            elif higher:
                ch["clashes"].append(
                    f"{nm} outranks this [{me}] session. "
                    f"Consider another time.")
            ch["suggested"].append({
                "action": "delete", "id": x.id, "label": label,
                "conflicts": [], "suggested": [], "clashes": [],
                "reason": f"frees the slot for {name}"})


def flatten(changes):
    """Primary changes plus their suggested moves, each approved on its own."""
    out, seen = [], set()
    for ch in changes:
        out.append(ch)
        for sg in ch.get("suggested", []):
            k = (sg["id"], sg["action"])
            if k not in seen:
                seen.add(k)
                out.append(sg)
    return out


def _owned(e):
    return e.get("extendedProperties", {}).get("private", {}).get(
        "jarvis") == "1"


def plannable(days=21, cap=80):
    """Events the model may refer to. Pepper's own (can be moved,
    deleted, re-prioritised) plus your other upcoming events
    (priority only). Titles only."""
    owned = my_events()
    now = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)
    others = api().events().list(
        calendarId="primary", singleEvents=True, orderBy="startTime",
        timeMin=now.isoformat(),
        timeMax=(now + dt.timedelta(days=days)).isoformat(),
        maxResults=100).execute().get("items", [])
    seen = {e["id"] for e in owned}
    return (owned + [e for e in others if e["id"] not in seen])[:cap]


def window_events(first_offset, days):
    """Every event (yours too) from local midnight of day `first_offset`
    for `days` days. Used by the date picker in the UI."""
    start = (dt.datetime.combine(dt.date.today(), dt.time.min)
             + dt.timedelta(days=first_offset)).astimezone()
    return api().events().list(
        calendarId="primary", singleEvents=True, orderBy="startTime",
        timeMin=start.isoformat(),
        timeMax=(start + dt.timedelta(days=days)).isoformat(),
        maxResults=250).execute().get("items", [])


def _prio(e):
    return e.get("extendedProperties", {}).get("private", {}).get(
        "priority") or "-"


def _label(e):
    s = e["start"].get("dateTime") or e["start"].get("date", "")
    when = f"{s[:10]} {s[11:16]}" if "T" in s else f"{s[:10]} all day"
    t = PREFIX.sub("", e.get("summary", "?"))
    return f"{when} [{_prio(e)}] {t}"


def stated_priority(request):
    """Priority the USER wrote ('priority A', 'B priority', 'prio c').
    The model's guess is never used for new events."""
    m = re.search(r"\bprio(?:rity)?\s*[:=]?\s*([abcd])\b|"
                  r"\b([abcd])\s*[- ]?\s*prio(?:rity)?\b",
                  request, re.I)
    return (m.group(1) or m.group(2)).upper() if m else None


AMPM = re.compile(r"(?<![\d:.])(\d{1,2})(?:[:h.](\d{2}))?\s*([ap])\.?m\b\.?",
                  re.I)
HM = re.compile(r"(?<![\d:.])(\d{1,2})[:h](\d{2})(?![\d:])")
BARE = re.compile(r"\b(?:at|to|from|until|around|by|à|vers)\s+(\d{1,2})"
                  r"(?![\d:]|\s*(?:am|pm|a\.m|p\.m|km|k\b|min|h\b|weeks?|"
                  r"days?|x\b|%))", re.I)


def _hhmm(h, m, pm):
    return f"{h % 12 + (12 if pm else 0):02d}:{m}"


def normalize(request):
    """'5:30pm' -> '17:30', '5 am' -> '05:00'. Done in code, not by the model."""
    def f(m):
        h, mm, ap = int(m.group(1)), m.group(2) or "00", m.group(3).lower()
        return _hhmm(h, mm, ap == "p") if 1 <= h <= 12 else m.group(0)
    return AMPM.sub(f, request)


def ambiguity(request, resolved=()):
    """First time with no am/pm and no 24h marker ('5:30', 'at 5').
    Returns {token, choices:[{label, text, time}]} or None. Leading zero,
    hour 12 or hour 13+ count as clear. Times in `resolved` ("11:30")
    were already answered by the user and are never asked again."""
    hit = None
    for rx in (HM, BARE):
        for m in rx.finditer(request):
            h = int(m.group(1))
            raw = m.group(1)
            if not 1 <= h <= 11 or (len(raw) == 2 and raw[0] == "0"):
                continue
            mm = m.group(2) if rx is HM else "00"
            if f"{h:02d}:{mm}" in resolved:
                continue
            span = m.span(1) if rx is BARE else m.span()
            if hit is None or span[0] < hit[0][0]:
                hit = (span, h, mm)
    if not hit:
        return None
    (a, b), h, mm = hit
    token = request[a:b]
    out = []
    for lab, pm in (("AM", False), ("PM", True)):
        t = _hhmm(h, mm, pm)
        out.append({"label": f"{t} ({lab})", "time": t,
                    "text": request[:a] + t + request[b:]})
    return {"token": token, "choices": out}


def _rel(d):
    n = (d - dt.date.today()).days
    return ("today" if n == 0 else "tomorrow" if n == 1 else
            "yesterday" if n == -1 else
            f"in {n} days" if n > 0 else f"{-n} days ago")


def _calendar_hint(today):
    return "\n".join(
        f"{(today + dt.timedelta(days=i)):%a %Y-%m-%d}"
        for i in range(21))


def enforce_times(request, raw):
    """If the user named exactly one clock time, every create/move uses
    it. The model must not shift your request to dodge a busy slot."""
    times = {f"{int(m.group(1)):02d}:{m.group(2)}"
             for m in HM.finditer(normalize(request))}
    if len(times) != 1:
        return raw
    t = next(iter(times))
    return [dict(c, start=t) if c.get("action") in ("create", "move")
            else c for c in raw]


def propose(request, mine=None, slots=None):
    """Ask the local model for changes. Returns validated list."""
    mine = plannable() if mine is None else mine
    slots = busy() if slots is None else slots
    today = dt.date.today()
    listing = "\n".join(
        f"{i}: {_label(e)}" + ("" if _owned(e) else "  (yours: priority only)")
        for i, e in enumerate(mine, 1)) or "none"
    system = (
        "You plan running sessions as calendar changes. "
        "Output JSON only.\n"
        "create: needs title, date (YYYY-MM-DD), start (HH:MM), "
        "minutes. move: needs ref, date, start. delete: needs ref.\n"
        "priority: needs ref and priority (A, B, C or D) and changes an "
        "existing session's priority. "
        "ref is the number from the list of existing planned "
        "sessions. Only entries NOT marked 'priority only' can be moved or "
        "deleted; any entry can get a priority. "
        "Use the date table to turn weekdays into dates. "
        "Never invent refs. Default start 07:00, 60 minutes. "
        "kind is race for races, run otherwise. A race with no "
        "duration: 5k 40, 10k 70, half 150, marathon 270, "
        "triathlon 360 minutes. Use EXACTLY the date and time the "
        "user asks for, even when it overlaps a busy time: overlaps "
        "are handled by the program, not by you. Never move, shift "
        "or drop a requested time. The busy list is only for finding "
        "a named slot: if the user says 'break' or 'lunch', use a "
        "busy entry with that name; if there is none, set clarify "
        "to a short question and return no changes. "
        "If the request is unclear, set clarify too.\n"
        f"Today: {today:%A %Y-%m-%d}\nDates:\n{_calendar_hint(today)}\n"
        f"Goals:\n{goals.as_text()}\n"
        f"Existing planned sessions:\n{listing}\n"
        f"Busy times (next 21 days):\n{_busy_text(slots)}")
    r = ollama.chat(
        model=MODEL, format=SCHEMA,
        options={"temperature": 0.1, "num_ctx": 8192},
        messages=[{"role": "system", "content": system},
                  {"role": "user", "content": request}])
    try:
        data = json.loads(r["message"]["content"])
        raw = data.get("changes", [])
        propose.clarify = (data.get("clarify") or "").strip()[:300]
    except (ValueError, KeyError, AttributeError):
        propose.clarify = ""
        return []
    raw = enforce_times(request, raw)
    out = validate(raw, mine, stated_priority(request))
    slots = _extend_slots(out, slots)
    propose.slots = slots
    recheck(out, slots)
    return out


propose.clarify = ""
propose.slots = []


def validate(raw, mine, req_prio=None):  # noqa
    """Drop anything malformed or out of bounds. Code decides, not the model."""
    out = []
    validate.notes = []
    today = dt.date.today()
    for c in raw[:MAX_PER_BATCH]:
        try:
            a = c["action"]
            item = {"action": a}
            if a in ("move", "delete", "priority"):
                ref = int(c["ref"])
                if not 1 <= ref <= len(mine):
                    validate.notes.append(
                        f"Skipped a {a}: there is no event number {ref}.")
                    continue
                ev = mine[ref - 1]
                if a in ("move", "delete") and not _owned(ev):
                    validate.notes.append(
                        f"Skipped {a} of '{_label(ev)}': Pepper did not "
                        f"create it, so it can only get a priority. "
                        f"Change it in Google Calendar.")
                    continue          # not Pepper's: priority only
                item["id"] = ev["id"]
                item["label"] = _label(ev)
                if a == "move":
                    pv = _prio(ev)
                    item["priority"] = None if pv == "-" else pv
                    item["minutes"] = int(
                        (_parse(ev["end"]["dateTime"])
                         - _parse(ev["start"]["dateTime"])
                         ).total_seconds() // 60)
            if a == "priority":
                p = str(c.get("priority", "")).upper()
                item["priority"] = p if p in PRIO else None
            if a in ("create", "move"):
                if a == "move":
                    old = _parse(ev["start"]["dateTime"])
                    d = dt.date.fromisoformat(c.get("date") or str(old.date()))
                    t = dt.time.fromisoformat(c.get("start") or
                                              old.strftime("%H:%M"))
                else:
                    d = dt.date.fromisoformat(c["date"])
                    t = dt.time.fromisoformat(c.get("start") or "07:00")
                if not today <= d <= today + dt.timedelta(days=730):
                    validate.notes.append(
                        f"Skipped a {a}: {d} is outside the allowed range.")
                    continue
                item["when"] = dt.datetime.combine(d, t)
            if a == "create":
                m = int(c.get("minutes") or 60)
                cap = MAX_RACE_HOURS if c.get("kind") == "race" \
                    else MAX_HOURS
                if not 10 <= m <= cap * 60:
                    continue
                item["title"] = PREFIX.sub("", (c.get("title") or "Run")
                                           .strip())[:100]
                item["priority"] = req_prio
                item["minutes"] = m
                item["notes"] = (c.get("notes") or "").strip()[:500]
                item["kind"] = "race" if c.get("kind") == "race" else "run"
            out.append(item)
        except (KeyError, ValueError, TypeError):
            continue
    return out


validate.notes = []


def core(ch):
    if ch["action"] == "create":
        t = (f"CREATE  {ch['when']:%a %Y-%m-%d %H:%M} "
             f"({_rel(ch['when'].date())}, {ch['minutes']} min)  "
             f"[{ch['priority'] or '?'}] {ch['title']}")
    elif ch["action"] == "move":
        t = (f"MOVE    {ch['label']}  ->  {ch['when']:%a %Y-%m-%d %H:%M} "
             f"({_rel(ch['when'].date())})")
    elif ch["action"] == "priority":
        p = ch["priority"]
        t = (f"PRIORITY  {ch['label']}  ->  "
             f"{p + ' (' + PRIO[p] + ')' if p else '?'}")
    else:
        t = f"DELETE  {ch['label']}"
    return t


def describe(ch):
    t = core(ch)
    if ch.get("reason"):
        t = "SUGGESTED " + t + f"\n         why: {ch['reason']}"
    if ch.get("conflicts"):
        t += "\n         !! OVERLAPS: " + "; ".join(ch["conflicts"])
    for c in ch.get("clashes", []):
        t += f"\n         ~~ {c}"
    return t


def _is_mine(service, event_id):
    e = service.events().get(calendarId="primary", eventId=event_id).execute()
    p = e.get("extendedProperties", {}).get("private", {})
    return p.get("jarvis") == "1", e


def apply(ch):
    """Execute ONE approved change. Re-checks ownership at write time."""
    s = api()
    if ch["action"] == "create":
        end = ch["when"] + dt.timedelta(minutes=ch["minutes"])
        p = ch["priority"]
        body = {"summary": f"[{p}] {ch['title']}", "colorId": COLOR[p],
                "description": ch["notes"],
                "start": {"dateTime": ch["when"].isoformat(), "timeZone": TZ},
                "end": {"dateTime": end.isoformat(), "timeZone": TZ},
                "extendedProperties": {"private": {
                    **TAG, "priority": p,
                    "kind": ch.get("kind", "run")}}}
        s.events().insert(calendarId="primary", body=body).execute()
        return "created"
    ok, e = _is_mine(s, ch["id"])
    if ch["action"] == "priority":
        # Harmless label + colour, so it works on any event you pick.
        # It does NOT give Pepper the right to move or delete it.
        p = ch["priority"]
        if p not in PRIO:
            return "refused: bad priority"
        title = PREFIX.sub("", e.get("summary", "Run"))
        priv = dict(e.get("extendedProperties", {}).get("private", {}))
        priv["priority"] = p
        try:
            s.events().patch(calendarId="primary", eventId=ch["id"], body={
                "summary": f"[{p}] {title}", "colorId": COLOR[p],
                "extendedProperties": {"private": priv}}).execute()
        except Exception as ex:
            return f"failed: {str(ex)[:120]} (you may not be allowed to edit it)"
        return "priority updated"
    if not ok:
        return "refused: not a Pepper event"
    if ch["action"] == "delete":
        s.events().delete(calendarId="primary", eventId=ch["id"]).execute()
        return "deleted"
    old_s = dt.datetime.fromisoformat(e["start"]["dateTime"])
    old_e = dt.datetime.fromisoformat(e["end"]["dateTime"])
    new_e = ch["when"] + (old_e - old_s)
    s.events().patch(calendarId="primary", eventId=ch["id"], body={
        "start": {"dateTime": ch["when"].isoformat(), "timeZone": TZ},
        "end": {"dateTime": new_e.isoformat(), "timeZone": TZ}}).execute()
    return "moved"


def ask_priorities(changes, ask=input):
    """Every new event and priority change must have a priority the
    user chose. Missing ones are asked, never defaulted."""
    for ch in changes:
        if ch["action"] not in ("create", "priority") or ch["priority"]:
            continue
        name = ch.get("title") or ch["label"]
        while True:
            a = ask(f"Priority for '{name}'?  A highest, B high, "
                    f"C medium, D low: ").strip().upper()
            if a in PRIO:
                ch["priority"] = a
                break
            print("Type A, B, C or D.")


def _num(ask, prompt, n):
    while True:
        a = ask(prompt).strip()
        if a.isdigit() and 1 <= int(a) <= n:
            return int(a)
        print(f"Type a number from 1 to {n}.")


def review(changes, slots=None, ask=input):
    """Terminal approval. Without a clash: type yes. With a clash you
    choose: keep it, use the next free slot, move or delete what is in
    the way, or skip. Nothing is written without your answer."""
    done, touched = [], set()
    slots = list(slots or [])
    for i, ch in enumerate(changes, 1):
        print(f"\n[{i}/{len(changes)}] {describe(ch)}")
        while True:
            if ch.get("id") in touched and ch["action"] in ("move", "delete"):
                done.append(f"{core(ch)} -> skipped (already changed)")
                break
            if not ch.get("conflicts"):
                if ask("Apply this? type yes: ").strip().lower() == "yes":
                    done.append(f"{core(ch)} -> {apply(ch)}")
                else:
                    done.append(f"{core(ch)} -> skipped")
                break
            opts = [("keep the overlap", "keep", None)]
            if ch.get("alt"):
                opts.append((f"use the next free slot: "
                             f"{ch['alt']:%a %Y-%m-%d %H:%M}", "alt", None))
            for sg in ch.get("suggested", []):
                if sg["id"] not in touched:
                    opts.append((f"{core(sg)}   ({sg['reason']})", "sg", sg))
            opts.append(("skip this change", "skip", None))
            for k, o in enumerate(opts, 1):
                print(f"  {k}) {o[0]}")
            kind, sg = opts[_num(ask, "Choose: ", len(opts)) - 1][1:]
            if kind == "skip":
                done.append(f"{core(ch)} -> skipped")
                break
            if kind == "keep":
                if ask("Type overlap to confirm: ").strip().lower() \
                        == "overlap":
                    done.append(f"{core(ch)} -> {apply(ch)}")
                else:
                    done.append(f"{core(ch)} -> skipped")
                break
            if kind == "alt":
                ch["when"] = ch["alt"]
            else:
                if ask(f"Apply '{core(sg)}'? type yes: ").strip().lower() \
                        != "yes":
                    continue
                done.append(f"{core(sg)} -> {apply(sg)}")
                touched.add(sg["id"])
                slots = [x for x in slots if x.id != sg["id"]]
                if sg["action"] == "move":
                    slots.append(Slot(
                        sg["when"], sg["when"] + dt.timedelta(
                            minutes=sg["minutes"]),
                        sg["label"], sg.get("priority"), sg["id"], True))
                ch["suggested"] = [x for x in ch.get("suggested", [])
                                   if x["id"] != sg["id"]]
            recheck(changes, slots)
            print("\nNow: " + describe(ch))
    return done


def main():
    print("Pepper. Describe run changes. Blank line quits.")
    print("Add 'priority A' to skip the question (A highest ... D low).\n"
          "Update: 'make Saturday's run priority B'.\n"
          "Example: 'Create easy 10k runs Tue and Thu at 18:30 for "
          "the next 3 weeks'")
    while True:
        q = normalize(input("\nYou: ").strip())
        if not q:
            return
        if races.is_ask(q):
            print(races.next_races_text())
            continue
        resolved = []
        while True:
            amb = ambiguity(q, resolved)
            if not amb:
                break
            ch_ = amb["choices"]
            a = input(f"You wrote '{amb['token']}'. 1 = {ch_[0]['label']}, "
                      f"2 = {ch_[1]['label']}: ").strip()
            if a in ("1", "2"):
                q = ch_[int(a) - 1]["text"]
                resolved.append(ch_[int(a) - 1]["time"])
        try:
            changes = propose(q)
        except Exception as e:
            print("Could not plan:", e)
            continue
        for n in validate.notes:
            print("Note:", n)
        if not changes:
            print(propose.clarify or
                  "No valid changes understood. Be more specific.")
            continue
        ask_priorities(changes)
        attach_suggestions(changes, propose.slots)
        print("\nProposed (nothing is written yet):")
        for ch in changes:
            print(" ", describe(ch))
        for line in review(changes, propose.slots):
            print(line)


if __name__ == "__main__":
    main()
