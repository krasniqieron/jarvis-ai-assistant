"""Training history, straight from Garmin, no AI involved.

Purpose: feeds the Training tab and the "prompt for Claude"
builder. Calls one read-only tool.
"""
import asyncio, datetime, json
from mcp import ClientSession
from mcp.client.stdio import stdio_client
from guard import READ
from jarvis import SERVER

KEEP = ("id", "name", "type", "start", "km", "duration",
        "pace", "avgHR", "maxHR", "ascentM", "trainingLoad",
        "teLabel", "hrZonesSec", "calories")
PERIODS = {1, 7, 14, 30, 90}   # days the UI may ask for


async def _fetch(days):
    today = datetime.date.today()
    args = {"startDate": str(today - datetime.timedelta(days=days)),
            "endDate": str(today), "limit": 200}
    async with stdio_client(SERVER) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            name = "listActivities"
            assert name in READ
            got = await s.call_tool(name, args)
            return "\n".join(x.text for x in got.content
                             if x.type == "text")


def parse(text):
    try:
        data = json.loads(text)
    except ValueError:
        return {"text": text[:3000]}
    if isinstance(data, dict):
        data = data.get("activities", [])
    if not isinstance(data, list):
        return {"text": text[:3000]}
    return {"activities": [
        {k: a[k] for k in KEEP if k in a}
        for a in data if isinstance(a, dict)]}


def latest(days=7):
    """Activities from the last `days` days (dates are by day)."""
    days = days if days in PERIODS else 7
    r = parse(asyncio.run(_fetch(days)))
    if "activities" in r:
        cutoff = datetime.datetime.now() - datetime.timedelta(
            days=days)
        keep = []
        for a in r["activities"]:
            try:
                when = datetime.datetime.fromisoformat(a["start"])
            except (KeyError, ValueError):
                keep.append(a)
                continue
            if when >= cutoff:
                keep.append(a)
        r["activities"] = keep
    return r
