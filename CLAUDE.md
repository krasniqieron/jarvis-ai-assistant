# Jarvis: project notes for Claude

Local, multi-agent training assistant. Runs on the user's own Windows PC with a local model (Ollama, `qwen2.5:7b`). Read `README.md` for setup and the user-facing description. This file covers what you need when changing the code.

## Commands

```bash
python -m jarvis run       # web UI on http://127.0.0.1:8765
python -m jarvis coach     # terminal chat with the coach
python -m jarvis mail      # Cronos in the terminal
python -m jarvis pepper    # Pepper in the terminal
python -m jarvis today     # today's calendar
python -m compileall -q jarvis   # quick syntax check
```

`jarvis.bat` wraps these for Windows (`jarvis run`). There is no test suite yet. Nothing here has been verified against a real Garmin, Google or Ollama setup by Claude; earlier work was checked with stubs (mocked `ollama`, `mcp`, `google*` modules) and a headless Chromium (Playwright) driving the UI. Say so when reporting results, and do not claim "works" beyond that.

## Layout

```
jarvis/
  __main__.py      CLI dispatch
  paths.py         ROOT and DATA (data/ is git-ignored); migrates old flat files into data/
  agents/          agammemnon.py (coach), cronos.py (mail), pepper.py (calendar)
  services/        garmin.py, google_api.py, guard.py, goals.py, races.py, claude_prompt.py
  ui/              server.py (stdlib http.server), page.html (single page), art.py (SVG art)
data/              user data: memory.db, goals.json, profile.md, coach_style.md  (never commit)
```

Imports are relative inside the package (`from ..services import goals`). Run with `python -m jarvis`, not `python jarvis/ui/server.py`.

## Hard rules (safety design: do not weaken)

The app reads untrusted text (emails, calendar invites). Safety comes from limiting what the code can do, not from prompt wording.

1. **Cronos has no tools.** `cronos.summarize` must never pass `tools=` to the model. Its output is shown, never saved to the coach's memory.
2. **Gmail and Calendar read access is read-only.** `google_api.py` asserts every scope ends in `.readonly`. Keep that assertion. Pepper's write scope (`calendar.events`) lives only in `agents/pepper.py` with its own token file.
3. **The model only proposes.** Pepper's model returns JSON; Python validates it (`validate`) and the user approves each change. Do not add a path where model output reaches a Google write without validation and approval.
4. **Move and delete only work on events Pepper created** (private extended property `jarvis=1`), re-checked at write time in `apply`. Setting a priority is allowed on any event; it only edits the title prefix, colour and a private property.
5. **The model never sees real event IDs.** It picks a list number; code maps it to the ID.
6. **New events need a priority (A to D) that the user chose.** `stated_priority` reads only what the user typed. The model's guess is discarded.
7. **Clashes need explicit acceptance.** A timed overlap requires typing `overlap` (UI and terminal). "Next free slot", "move the one in the way" and "delete the one in the way" are separate suggested changes, each approved on its own. Only lower-priority Pepper sessions get a suggested move.
8. **Ambiguous times are asked, not guessed.** `normalize` and `ambiguity` run in code before the model sees the request.
9. **UI security:** bind to 127.0.0.1 only, check the `Host` header, require the per-start `X-Jarvis-Token`, render untrusted text with `textContent` (never `innerHTML`), run slow jobs one at a time. The browser never sends event IDs, titles or times for a proposal back to the server; it sends a plan id, a change key and the user's choice. Proposals expire after 15 minutes (`PLAN_TTL`).
10. **Garmin tools:** the coach may only call the read tools in `ALLOWED` / `guard.READ`. Anything else goes through `guard.approved`, which asks the user.

## Conventions and gotchas

- **Standard library UI.** pandas and Gradio were blocked by the user's Windows Application Control policy, so the web UI uses `http.server` and plain JS. Do not add heavy dependencies. `pip.exe` can be blocked too; the documented install form is `python -m pip`.
- **Windows first.** The Garmin MCP server starts with `npx.cmd` (`services/garmin.py`). Use `npx` on other platforms.
- **`mcp<2`** is pinned in `requirements.txt` on purpose.
- **Personal data lives in `data/`.** Never write personal files next to the code, and never commit `data/`, tokens or `client_secret*.json`. Secrets normally sit in `~/.jarvis`.
- **Timezone:** Europe/Paris. Pepper writes events with `TZ = "Europe/Paris"`.
- **Coach style** is the editable file `data/coach_style.md` (default text in `agents/agammemnon.py`). The coach answers in a fixed format: Verdict, Evidence, Do this, Rule. It must never invent numbers and must never tell the user to train through pain, injury, dizziness, chest pain or fever.
- **Memory** is SQLite (`data/memory.db`): the last 8 chat messages and last 20 notes are re-sent each call. The model is never trained on user data.
- **`page.html` is a single file** with inline CSS and JS. It is read by `ui/server.py`, which substitutes the SVG art placeholders. Keep it self-contained, with no external assets.
- **Pepper's calendar window:** proposals look 21 days ahead, plus a 15-day window around any later date. Plans older than the TTL are refused.
- Strava is deliberately not used (its API terms prohibit AI use).

## When changing things

- After editing, run `python -m compileall -q jarvis` and import every module, then exercise the changed flow with stubs. For UI changes, drive it in a headless browser and check for JS errors.
- Keep replies to the user honest about what was and was not tested, and which files they need to replace.
- Not built yet: voice, a Pepper-driven plan from the coach's output, a `LICENSE`, a real test suite.
