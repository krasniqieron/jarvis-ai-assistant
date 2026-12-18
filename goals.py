"""Your goals, saved in goals.json next to the code.

Purpose: the Training tab edits them and the coach reads them.
"""
import datetime, json, pathlib

FILE = pathlib.Path(__file__).parent / "goals.json"
DEFAULTS = [
    {"title": "Sub-3h marathon", "date": ""},
    {"title": "Ironman", "date": "2029-06-01"},
]


def clean(items):
    out = []
    for g in (items if isinstance(items, list) else [])[:20]:
        if not isinstance(g, dict):
            continue
        title = str(g.get("title", "")).strip()[:100]
        date = str(g.get("date", "")).strip()
        if date:
            try:
                datetime.date.fromisoformat(date)
            except ValueError:
                date = ""
        if title:
            out.append({"title": title, "date": date})
    return out


def save(items):
    items = clean(items)
    FILE.write_text(json.dumps(items, indent=2),
                    encoding="utf-8")
    return items


def load():
    if not FILE.exists():
        return save(DEFAULTS)
    try:
        return clean(json.loads(
            FILE.read_text(encoding="utf-8-sig")))
    except ValueError:
        return []


def as_text():
    lines = [f"- {g['title']}" +
             (f" on {g['date']}" if g["date"] else " (no date)")
             for g in load()]
    return "\n".join(lines) or "None set."
