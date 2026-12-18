# Jarvis: a local, multi-agent training assistant

A personal assistant that runs on your own PC. It reads your Garmin data, your sport emails and your Google Calendar, coaches you, and plans your runs. The language model runs locally on [Ollama](https://ollama.com), so there are no API fees and your data is not sent to a cloud AI.

> **Status: personal project.** It works on the author's setup (Windows). It is not audited, it is not a medical or coaching service, and you should read the code before you give it access to your accounts.

## The agents

| Agent | Role | What it can do |
|---|---|---|
| **Agammemnon** | Strict endurance coach | Reads Garmin (activities, sleep, HRV), your goals, profile and notes. Answers in a fixed format: Verdict, Evidence, Do this, Rule. |
| **Cronos** | Mail reader | Reads only emails that match sport and race keywords and summarizes them. Has **no tools**, so it cannot act on anything an email says. |
| **Pepper** | Calendar planner | Creates, moves and deletes **only events it created**, and sets A to D priorities. Every change needs your approval. |

Other features: training dashboard with a period selector (1 day to 3 months), goals with countdowns, a "next race" lookup (type `race`), double-booking detection with next-free-slot suggestions, AM/PM questions for ambiguous times, and an optional "build a prompt for Claude" panel where you review everything before it leaves your PC.

## How it works

```
 Browser UI (127.0.0.1 only)  /  terminal
        |
   ui.py  ->  jarvis.py (coach)  ->  Ollama (qwen2.5:7b, local)
        |            |
        |            +-> MCP server -> Garmin Connect (read-only tools)
        |
        +-> mail_agent.py (Cronos)  -> google_read.py -> Gmail (read-only)
        +-> pepper.py (Pepper)      -> Google Calendar (events scope)
        +-> races.py                -> Calendar (read) + dated goals
```

| File | Purpose |
|---|---|
| `ui.py` | Local web UI (standard library only) with Training, Agammemnon, Cronos and Pepper tabs |
| `jarvis.py` | The coach: system prompt, memory, tool loop |
| `guard.py` | Allow-list of read-only Garmin tools; anything else asks you first |
| `training.py` | Loads and summarizes Garmin activities |
| `goals.py` | Your goals (`goals.json`) |
| `google_read.py` | The only place that reads Gmail and Calendar. Read-only scopes, with a hard check in code |
| `mail_agent.py` | Cronos |
| `pepper.py` | Pepper: proposals, validation, clash handling, approved writes |
| `races.py` | Next-race lookup |
| `claude_prompt.py` | Builds an optional prompt for Claude from your own data |
| `jarvis.bat` | Windows launcher: `jarvis run` |

## Technologies

- **Python 3.10+**, standard-library HTTP server and SQLite (no web framework)
- **[Ollama](https://ollama.com)** with `qwen2.5:7b` (Apache 2.0) as the local model
- **[Model Context Protocol](https://modelcontextprotocol.io)** (`mcp` Python client) talking to [`@indaco/garmin-personal-mcp`](https://www.npmjs.com/package/@indaco/garmin-personal-mcp) through `npx`
- **Google Calendar and Gmail APIs** with OAuth (`google-api-python-client`, `google-auth-oauthlib`)
- Plain HTML, CSS and JavaScript for the UI (no external assets)


## Setup

### 1. Get the code

```bash
git clone <your-repo-url> C:\jarvis
cd C:\jarvis
python -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
```

If `pip.exe` is blocked by a Windows policy on your machine, `python -m pip` is the form that usually works. Do not disable your security settings to get around it.

### 2. Local model

```bash
ollama pull qwen2.5:7b
```

If `ollama` is not recognized, use the full path to `ollama.exe` or restart your terminal.

### 3. Garmin

```bash
npx -y @indaco/garmin-personal-mcp@latest setup
```

Follow the prompts. The key stays on your machine. Check the tools load by running the coach once (step 6). `SERVER` in `jarvis.py` uses `@latest`; pin a version there if you want repeatable behaviour.

### 4. Google (optional: Cronos, Pepper, races, `/today`)

1. Go to the [Google Cloud Console](https://console.cloud.google.com), create a project, and enable the **Gmail API** and **Google Calendar API**. No billing account is needed.
2. Configure the OAuth consent screen (External, add yourself as a test user) and add these scopes:
   - `gmail.readonly`
   - `calendar.readonly`
   - `calendar.events` (only needed for Pepper's writes)
3. Create an **OAuth client ID** of type **Desktop app** and download the JSON.
4. Save it as `~/.jarvis/client_secret.json` (on Windows: `C:\Users\<you>\.jarvis\client_secret.json`). This folder is outside the repo on purpose.
5. The first time something needs Google, a browser window asks you to sign in. Tokens are saved next to the client file.

Note: while the OAuth app is in "Testing" status, Google expires tokens after 7 days. You just sign in again.

Cronos and the coach use the **read-only** token. Pepper uses its **own** token (`pepper_token.json`) with the narrower `calendar.events` scope.

### 5. Personalize

```bash
copy profile.example.md profile.md
```

Edit `profile.md` with your times, weekly volume and injuries. Your goals are edited in the Training tab and saved to `goals.json`. The coach's tone lives in `coach_style.md`, created on first run; edit it to make the coach stricter or gentler.

### 6. Run

Edit `jarvis.bat` if you cloned somewhere other than `C:\jarvis`, then:

```bash
jarvis run        :: web UI at http://127.0.0.1:8765
jarvis coach      :: terminal chat with the coach
jarvis mail       :: Cronos in the terminal
jarvis pepper     :: Pepper in the terminal
jarvis today      :: today's calendar
```

Without the launcher: `python ui.py`.

## Using it

- **Training tab:** pick a period and load your Garmin activities. No AI is involved.
- **Agammemnon:** ask about your training. Type `race` for your next race, `/today` for today's calendar, `/note ...` to save a note the coach will remember.
- **Cronos:** enter keywords, read matching emails (addresses and links are hidden), and summarize the ones you select.
- **Pepper:** type a request like *"add easy 10k runs Tuesday and Thursday at 18:30 for 3 weeks"*, choose a priority (A highest to D lowest) for each new session, review the proposal, and apply each change. Use *My planned sessions* to move, delete or re-prioritize events and to look at today, tomorrow, 7 days, 15 days or a month.

## Safety model

The assistant reads untrusted text (emails, calendar invites), so safety comes from limiting what it *can* do, not from asking the model to behave.

- **The model never writes anything.** Pepper's model only proposes. Code validates the proposal (real dates, sensible durations, limits) and shows it to you.
- **You approve every change**, one at a time. Overlaps need an explicit choice.
- **Pepper only moves or deletes events it created** (tagged `jarvis=1`), checked again at write time. Priorities can be set on any event; that only changes the title prefix and colour.
- **Cronos has no tools** and its summaries are never saved into the coach's memory.
- **Read-only by default:** the Gmail and Calendar token is limited to `.readonly` scopes, enforced by an assertion in `google_read.py`. Garmin tools outside an allow-list ask for your approval in the terminal.
- **The UI is local only:** it binds to `127.0.0.1`, checks the `Host` header, requires a per-start token, and renders untrusted text with `textContent`.
- **Your data stays on your PC.** The model is not trained on it; it is re-sent as context on each call (last 8 chat messages, last 20 notes).

What this does not protect against: a compromised PC, a malicious package, or you approving a bad change without reading it. Read each proposal.

## What is not in the repo

`.gitignore` keeps these out: `memory.db` (chat history and notes), `goals.json`, `profile.md`, `coach_style.md`, any `token.json`, `pepper_token.json`, `client_secret*.json`, `.env`, `.venv`. Secrets are stored in `~/.jarvis`, outside the project folder. Before your first push, run `git status` and check that none of them is listed.

## Known limitations

- A 7B model is weak at multi-week planning and sometimes drifts from the answer format. The "Ask Claude" panel exists for harder questions.
- Windows-first. The launcher is a `.bat` file and the Garmin server is started with `npx.cmd`.
- Only the Garmin tools you allow are available; there is no Strava (its API terms prohibit AI use).
- No voice assistant yet.
- Tested mostly with stubs and a headless browser during development; expect rough edges on a different setup. Issues and pull requests are welcome.

## Other platforms

On macOS or Linux, change `command="npx.cmd"` to `"npx"` in `jarvis.py` and run `python ui.py` instead of the `.bat` launcher.

## License

No license has been chosen yet. Add a `LICENSE` file (for example MIT) before others reuse the code. Without one, the default is "all rights reserved".

## Credits

Garmin access through [`@indaco/garmin-personal-mcp`](https://www.npmjs.com/package/@indaco/garmin-personal-mcp). Local model: Qwen2.5 by Alibaba Cloud, served by Ollama.
