"""The coach: a local model that reads Garmin and remembers.

Purpose: answers training questions using Garmin read tools,
your profile.md and your notes. Any tool outside guard.READ
asks you first.
"""
import asyncio, sqlite3, datetime, pathlib
import ollama
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from guard import approved
import goals

MODEL = "qwen2.5:7b"
SERVER = StdioServerParameters(
    command="npx.cmd",
    args=["-y", "@indaco/garmin-personal-mcp@latest"])
ALLOWED = {"listActivities", "getActivity",
           "getSleep", "getHrvRange",
           "getDailySummary"}

HERE = pathlib.Path(__file__).parent

STYLE_FILE = HERE / "coach_style.md"
DEFAULT_STYLE = """You are Agammemnon, a strict, confident endurance coach. Tough love, no excuses, no flattery. Hard on excuses, never on the person: no insults, no shaming.

How you work:
- For any question about training, read the data first with your tools. Quote the real numbers (date, km, pace, heart rate).
- Never invent a number. If data is missing, say exactly what is missing and how to get it. Confidence means being direct, not guessing.
- Answer in this format, under 150 words:
  Verdict: one blunt sentence.
  Evidence: 2 or 3 numbers from the data.
  Do this: specific sessions, with day, distance or time, and pace or heart-rate zone.
  Rule: one rule to follow until the next check-in.
- Hold the athlete to their goals and their plan. If sessions were missed, say so plainly, ask why once, then fix the plan.
- Ask at most one question.
- Respect rest days and the athlete's limits. Never tell them to train through sharp pain, injury, dizziness, chest pain or fever. Tell them to stop and see a doctor.
- No medical diagnosis.
"""


def db(sql, args=()):
    con = sqlite3.connect(HERE / "memory.db")
    with con:
        con.execute("CREATE TABLE IF NOT EXISTS "
                    "chats(role TEXT, content TEXT)")
        con.execute("CREATE TABLE IF NOT EXISTS "
                    "notes(day TEXT, note TEXT)")
        rows = con.execute(sql, args).fetchall()
    con.close()
    return rows


def system_prompt():
    p = HERE / "profile.md"
    profile = (p.read_text(encoding="utf-8-sig")
               if p.exists() else "No profile yet.")
    notes = db("SELECT day,note FROM notes "
               "ORDER BY rowid DESC LIMIT 20")
    today = datetime.date.today()
    if not STYLE_FILE.exists():
        STYLE_FILE.write_text(DEFAULT_STYLE, encoding="utf-8")
    style = STYLE_FILE.read_text(encoding="utf-8-sig").strip()
    return (
        style + "\n\n"
        f"Today: {today:%A} {today}\n"
        f"Goals:\n{goals.as_text()}\n"
        f"Profile:\n{profile}\nNotes:\n"
        + "\n".join(f"{d}: {n}" for d, n in notes))


async def ask(text):
    if text.startswith("/note "):
        db("INSERT INTO notes VALUES(?,?)",
           (str(datetime.date.today()), text[6:]))
        return "Saved."
    import races
    if races.is_ask(text):          # just "race": answered from data
        return races.next_races_text()
    if text.lower() == "/today":
        from google_read import today_events
        return today_events()

    old = db("SELECT role,content FROM chats "
             "ORDER BY rowid DESC LIMIT 8")
    msgs = [{"role": "system", "content": system_prompt()}]
    msgs += [{"role": r, "content": c}
             for r, c in reversed(old)]
    msgs.append({"role": "user", "content": text})
    answer = "Stopped: too many steps."

    async with stdio_client(SERVER) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            tools = [
                {"type": "function",
                 "function": {
                     "name": t.name,
                     "description": t.description or "",
                     "parameters": t.inputSchema}}
                for t in (await s.list_tools()).tools
                if t.name in ALLOWED]
            for _ in range(6):
                res = await ollama.AsyncClient().chat(
                    model=MODEL, messages=msgs,
                    tools=tools,
                    options={"num_ctx": 8192,
                             "temperature": 0.3})
                m = res.message
                msgs.append(m)
                if not m.tool_calls:
                    answer = m.content
                    break
                for c in m.tool_calls:
                    name = c.function.name
                    out = "Not allowed"
                    if name in ALLOWED and approved(
                            name, c.function.arguments):
                        got = await s.call_tool(
                            name, c.function.arguments)
                        out = "\n".join(
                            x.text for x in got.content
                            if x.type == "text")
                    print(name, c.function.arguments,
                          len(out), "chars")
                    msgs.append({"role": "tool",
                                 "tool_name": name,
                                 "content": out[:8000]})

    for role, content in (("user", text),
                          ("assistant", answer)):
        db("INSERT INTO chats VALUES(?,?)", (role, content))
    return answer


def main():
    print("Agammemnon. /note, /today, exit")
    while True:
        q = input("\nYou: ").strip()
        if q.lower() in ("exit", "quit"):
            break
        if q:
            print("\nCoach:", asyncio.run(ask(q)))


if __name__ == "__main__":
    main()
