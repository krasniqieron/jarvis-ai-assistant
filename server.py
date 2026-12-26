"""Local web UI: Training, Agammemnon (coach) and Cronos (mail).

Purpose: one page at http://127.0.0.1:8765 in your browser.
Uses only Python's standard library (no Gradio or pandas).
Only your own computer can reach it, and every request needs
a secret token that is generated each time you start it.
"""
import asyncio, datetime, json, pathlib, re, secrets, threading, time, webbrowser
from urllib.parse import urlsplit, parse_qs
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from ..agents import agammemnon as coach, cronos, pepper
from ..services import claude_prompt, garmin, goals, google_api, races
from ..services.google_api import DEFAULT_KEYWORDS
from .art import ART_PARTS

PORT = 8765
HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
TOKEN = secrets.token_urlsafe(24)
LOCK = threading.Lock()  # one slow job at a time
MAIL = []                # last fetched emails (kept server-side)
PLAN_LOCK = threading.Lock()
PLAN = {"id": 0, "at": 0.0, "changes": [], "slots": [],
        "done": {}, "clarify": "", "notes": []}   # Pepper's current proposal
PLAN_TTL = 900           # a proposal goes stale after 15 minutes

PAGE = (pathlib.Path(__file__).parent / "page.html").read_text(encoding="utf-8")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send_json(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def allowed(self):
        if self.headers.get("Host") not in HOSTS:
            self.send_json(403, {"error": "bad host"})
            return False
        return True

    def authed(self):
        if not self.allowed():
            return False
        if not secrets.compare_digest(
                self.headers.get("X-Jarvis-Token", ""), TOKEN):
            self.send_json(403, {"error": "bad token"})
            return False
        return True

    def do_GET(self):
        if self.path == "/":
            if not self.allowed():
                return
            page = (PAGE.replace("__TOKEN__", TOKEN)
                    .replace("__DEFKW__", DEFAULT_KEYWORDS))
            for key, art in ART_PARTS.items():
                page = page.replace(key, art)
            data = page.encode()
            self.send_response(200)
            self.send_header("Content-Type",
                             "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
        elif urlsplit(self.path).path == "/api/training":
            if self.authed():
                q = parse_qs(urlsplit(self.path).query)
                try:
                    days = int(q.get("days", ["7"])[0])
                except ValueError:
                    days = 7
                self.run(lambda: garmin.latest(days))
        elif self.path == "/api/status":
            if self.authed():
                self.run(self.status)
        elif urlsplit(self.path).path == "/api/pepper/events":
            if self.authed():
                q = parse_qs(urlsplit(self.path).query)
                every = q.get("all", ["0"])[0] == "1"
                rng = q.get("range", ["7"])[0]
                self.run(lambda: self.pep_events(every, rng))
        elif self.path == "/api/goals":
            if self.authed():
                self.run(lambda: {"goals": goals.load()},
                         slow=False)
        elif self.path == "/api/history":
            if self.authed():
                self.run(self.history, slow=False)
        else:
            self.send_json(404, {"error": "not found"})

    def do_POST(self):
        if not self.authed():
            return
        try:
            n = int(self.headers.get("Content-Length", 0))
            if n > 20000:
                raise ValueError("too big")
            body = json.loads(self.rfile.read(n) or b"{}")
            if not isinstance(body, dict):
                raise ValueError("not an object")
        except Exception:
            self.send_json(400, {"error": "bad request"})
            return
        p = self.path
        if p == "/api/coach":
            text = str(body.get("text", ""))[:2000]
            self.run(lambda: {"answer":
                              asyncio.run(coach.ask(text))})
        elif p == "/api/coach/edit":
            text = str(body.get("text", ""))[:2000]
            self.run(lambda: self.undo(text), slow=False)
        elif p == "/api/coach/clear":
            self.run(self.clear, slow=False)
        elif p == "/api/goals":
            items = body.get("goals", [])
            self.run(lambda: {"goals": goals.save(items)},
                     slow=False)
        elif p == "/api/claude-prompt":
            q = str(body.get("question", ""))[:2000]
            inc = body.get("include", {})
            inc = inc if isinstance(inc, dict) else {}
            self.run(lambda: {"prompt": claude_prompt.build(q, inc)})
        elif p == "/api/pepper/plan":
            text = str(body.get("text", ""))[:1000]
            res = [x for x in (body.get("resolved") or [])[:10]
                   if isinstance(x, str) and re.fullmatch(r"\d\d:\d\d", x)]
            self.run(lambda: self.pep_plan(text, res))
        elif p == "/api/pepper/when":
            self.run(lambda: self.pep_when(body), slow=False)
        elif p == "/api/pepper/move":
            self.run(lambda: self.pep_move(body))
        elif p == "/api/pepper/delete":
            self.run(lambda: self.pep_delete(body))
        elif p == "/api/pepper/priority":
            self.run(lambda: self.pep_priority(body), slow=False)
        elif p == "/api/pepper/apply":
            self.run(lambda: self.pep_apply(body))
        elif p == "/api/pepper/set-priority":
            self.run(lambda: self.pep_set_priority(body))
        elif p == "/api/mail":
            kw = str(body.get("keywords", ""))[:200]
            self.run(lambda: self.fetch_mail(kw))
        elif p == "/api/mail/summary":
            ids = body.get("include", [])
            self.run(lambda: self.summarize_mail(ids))
        else:
            self.send_json(404, {"error": "not found"})

    def run(self, fn, slow=True):
        if slow and not LOCK.acquire(blocking=False):
            self.send_json(409, {"error": "busy, try again"})
            return
        try:
            self.send_json(200, fn())
        except Exception as e:
            print("ERROR:", repr(e))
            self.send_json(500, {"error": str(e)[:300]})
        finally:
            if slow:
                LOCK.release()

    @staticmethod
    def history():
        rows = coach.db("SELECT role,content FROM chats "
                         "ORDER BY rowid DESC LIMIT 30")
        return {"messages": [{"role": r, "content": c}
                             for r, c in reversed(rows)]}

    @staticmethod
    def status():
        """Check each connected app with a harmless read."""
        out = {}

        def check(key, fn):
            try:
                out[key] = {"ok": True, "detail": fn()}
            except Exception as e:
                out[key] = {"ok": False,
                            "detail": (str(e) or type(e).__name__)[:150]}

        def garmin():
            r = garmin.latest(1)
            if "activities" not in r:
                raise RuntimeError("Unexpected reply from Garmin")
            return f"{len(r['activities'])} recent activity found"

        check("garmin", garmin)
        check("calendar", google_api.check_calendar)
        check("gmail", google_api.check_gmail)
        return out

    # ----- Pepper: the browser never sends event ids, times or titles
    # for a proposal. It only says which change (key) and what you chose.
    @staticmethod
    def _pep_item(ch, key):
        return {"key": key, "action": ch["action"],
                "text": pepper.core(ch), "why": ch.get("reason", ""),
                "overlaps": ch.get("conflicts", []),
                "clashes": ch.get("clashes", []),
                "priority": ch.get("priority"),
                "when": (ch["when"].strftime("%Y-%m-%dT%H:%M")
                         if ch["action"] in ("create", "move") else ""),
                "alt": (ch["alt"].strftime("%a %Y-%m-%d %H:%M")
                        if ch.get("alt") else ""),
                "needs_priority": ch["action"] in ("create", "priority"),
                "done": PLAN["done"].get(key, ""), "suggested": []}

    @staticmethod
    def _pep_ser():
        items, seen = [], set()
        for i, ch in enumerate(PLAN["changes"]):
            it = Handler._pep_item(ch, str(i))
            for j, sg in enumerate(ch.get("suggested", [])):
                k = (sg["id"], sg["action"])
                if k in seen:
                    continue
                seen.add(k)
                it["suggested"].append(Handler._pep_item(sg, f"{i}.{j}"))
            items.append(it)
        return {"id": PLAN["id"], "changes": items,
                "clarify": PLAN["clarify"], "notes": PLAN["notes"]}

    @staticmethod
    def _pep_find(body):
        if body.get("plan") != PLAN["id"] or not PLAN["id"]:
            raise ValueError("This proposal was replaced. Plan again.")
        if time.time() - PLAN["at"] > PLAN_TTL:
            raise ValueError("This proposal is stale. Plan again.")
        key = str(body.get("key", ""))
        try:
            parts = [int(x) for x in key.split(".")]
            ch = PLAN["changes"][parts[0]]
            if len(parts) == 2:
                ch = ch["suggested"][parts[1]]
            elif len(parts) != 1:
                raise IndexError
        except (ValueError, IndexError):
            raise ValueError("Unknown change.")
        return key, ch

    @staticmethod
    def pep_plan(text, resolved=()):
        if races.is_ask(text):              # just "race"
            return {"info": races.next_races_text()}
        text = pepper.normalize(text)       # 5pm -> 17:00, in code
        amb = pepper.ambiguity(text, resolved)   # '5:30' -> ask AM or PM
        if amb:
            return {"ask": True, **amb}
        changes = pepper.propose(text)
        slots = pepper.propose.slots
        pepper.attach_suggestions(changes, slots)
        with PLAN_LOCK:
            PLAN.update(id=PLAN["id"] + 1, at=time.time(),
                        changes=changes, slots=slots, done={},
                        clarify=pepper.propose.clarify,
                        notes=list(pepper.validate.notes))
            return Handler._pep_ser()

    @staticmethod
    def _when(v):
        w = datetime.datetime.fromisoformat(str(v)).replace(
            second=0, microsecond=0, tzinfo=None)
        today = datetime.date.today()
        if not today <= w.date() <= today + datetime.timedelta(days=730):
            raise ValueError("Date out of range.")
        return w

    @staticmethod
    def pep_when(body):
        """You can correct the date or time of a proposal before applying."""
        with PLAN_LOCK:
            key, ch = Handler._pep_find(body)
            i = key.split(".")[0]
            if "." in key or ch["action"] not in ("create", "move") \
                    or any(k == i or k.startswith(i + ".")
                           for k in PLAN["done"]):
                raise ValueError("Cannot edit the time here.")
            if body.get("free"):             # use the next free slot
                if not ch.get("alt"):
                    raise ValueError("No free slot was found.")
                ch["when"] = ch["alt"]
            else:
                ch["when"] = Handler._when(body.get("when"))
            pepper.recheck(PLAN["changes"], PLAN["slots"])
            pepper.attach_suggestions([ch], PLAN["slots"])
            return Handler._pep_ser()

    @staticmethod
    def pep_move(body):
        eid = str(body.get("id", ""))
        if body.get("confirm") is not True or not eid or len(eid) > 200:
            raise ValueError("Bad request.")
        res = pepper.apply({"action": "move", "id": eid, "label": "",
                            "when": Handler._when(body.get("when"))})
        return {"result": res}

    @staticmethod
    def pep_delete(body):
        eid = str(body.get("id", ""))
        if body.get("confirm") is not True or not eid or len(eid) > 200:
            raise ValueError("Bad request.")
        return {"result": pepper.apply({"action": "delete", "id": eid,
                                        "label": ""})}

    @staticmethod
    def pep_priority(body):
        with PLAN_LOCK:
            key, ch = Handler._pep_find(body)
            p = str(body.get("priority", "")).upper()
            if "." in key or p not in pepper.PRIO \
                    or ch["action"] not in ("create", "priority"):
                raise ValueError("Cannot set a priority here.")
            if key in PLAN["done"]:
                raise ValueError("Already applied.")
            ch["priority"] = p
            pepper.attach_suggestions([ch], PLAN["slots"])
            return Handler._pep_ser()

    @staticmethod
    def pep_apply(body):
        with PLAN_LOCK:
            key, ch = Handler._pep_find(body)
            if key in PLAN["done"]:
                raise ValueError("Already applied.")
            if ch["action"] in ("create", "priority") \
                    and not ch.get("priority"):
                raise ValueError("Choose a priority first.")
            word = "overlap" if ch.get("conflicts") else "yes"
            if str(body.get("confirm", "")).strip().lower() != word:
                raise ValueError(f'Type "{word}" to confirm.')
            res = pepper.apply(ch)
            PLAN["done"][key] = res
            if "." in key and ch["action"] in ("move", "delete"):
                # the event in the way is gone or moved: update the picture
                PLAN["slots"] = [x for x in PLAN["slots"]
                                 if x.id != ch["id"]]
                if ch["action"] == "move":
                    PLAN["slots"].append(pepper.Slot(
                        ch["when"], ch["when"] + datetime.timedelta(
                            minutes=ch["minutes"]),
                        ch["label"], ch.get("priority"), ch["id"], True))
                for i, p in enumerate(PLAN["changes"]):
                    for j, sg in enumerate(p.get("suggested", [])):
                        k = f"{i}.{j}"
                        if sg["id"] == ch["id"] and k != key \
                                and k not in PLAN["done"]:
                            PLAN["done"][k] = "skipped: event already changed"
                pepper.recheck(PLAN["changes"], PLAN["slots"])
            return {"result": res, "plan": Handler._pep_ser()}

    RANGES = {"today": (0, 1), "tomorrow": (1, 1), "7": (0, 7),
              "15": (0, 15), "30": (0, 30)}

    @staticmethod
    def pep_events(every, rng="7"):
        """Pepper's own sessions and anything with a priority; with
        'every', all your upcoming events (priority can be set on any)."""
        out = []
        first, days = Handler.RANGES.get(rng, (0, 7))
        for e in pepper.window_events(first, days):
            pv = pepper._prio(e)
            if not (every or pepper._owned(e) or pv != "-"):
                continue
            out.append({"id": e["id"], "text": pepper._label(e),
                        "priority": None if pv == "-" else pv,
                        "owned": pepper._owned(e),
                        "when": (e["start"].get("dateTime") or "")[:16]})
        return {"events": out}

    @staticmethod
    def pep_set_priority(body):
        p = str(body.get("priority", "")).upper()
        eid = str(body.get("id", ""))
        if body.get("confirm") is not True or p not in pepper.PRIO \
                or not eid or len(eid) > 200:
            raise ValueError("Bad request.")
        res = pepper.apply({"action": "priority", "id": eid,
                            "priority": p, "label": ""})
        return {"result": res}

    @staticmethod
    def clear():
        coach.db("DELETE FROM chats")
        return {"ok": True}

    @staticmethod
    def undo(text):
        """Remove the latest exchange so it can be edited."""
        rows = coach.db("SELECT rowid,role,content FROM chats "
                         "ORDER BY rowid DESC LIMIT 2")
        if (len(rows) == 2 and rows[0][1] == "assistant"
                and rows[1][1] == "user"
                and rows[1][2] == text):
            coach.db("DELETE FROM chats WHERE rowid IN (?,?)",
                      (rows[0][0], rows[1][0]))
            return {"ok": True}
        return {"ok": False}

    @staticmethod
    def fetch_mail(keywords):
        MAIL[:] = cronos.fetch(keywords)
        return {"items": [
            {"i": i, "date": m["date"], "subject": m["subject"],
             "snippet": m["snippet"], "flagged": m["flagged"]}
            for i, m in enumerate(MAIL)]}

    @staticmethod
    def summarize_mail(ids):
        texts = [MAIL[i]["text"] for i in ids
                 if isinstance(i, int) and 0 <= i < len(MAIL)]
        return {"summary": cronos.summarize(texts)}


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    url = f"http://127.0.0.1:{PORT}"
    print("Jarvis is running at", url)
    print("Press Ctrl+C here to stop.")
    threading.Timer(1, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass

