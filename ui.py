"""Local web UI: Training, Agammemnon (coach) and Cronos (mail).

Purpose: one page at http://127.0.0.1:8765 in your browser.
Uses only Python's standard library (no Gradio or pandas).
Only your own computer can reach it, and every request needs
a secret token that is generated each time you start it.
"""
import asyncio, datetime, json, re, secrets, threading, time, webbrowser
from urllib.parse import urlsplit, parse_qs
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import goals
import google_read
import jarvis
import mail_agent
import pepper
import races
import training
import claude_prompt
from google_read import DEFAULT_KEYWORDS

PORT = 8765
HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
TOKEN = secrets.token_urlsafe(24)
LOCK = threading.Lock()  # one slow job at a time
MAIL = []                # last fetched emails (kept server-side)
PLAN_LOCK = threading.Lock()
PLAN = {"id": 0, "at": 0.0, "changes": [], "slots": [],
        "done": {}, "clarify": "", "notes": []}   # Pepper's current proposal
PLAN_TTL = 900           # a proposal goes stale after 15 minutes

import math, random


def _hud():
    ticks = "".join(
        f'<line x1="200" y1="14" x2="200" y2="{24 if i % 5 == 0 else 19}" '
        f'transform="rotate({i * 6} 200 200)"/>' for i in range(60))
    return f"""<svg viewBox="0 0 400 400" fill="none" stroke="#3fe0ff">
<defs><radialGradient id="core"><stop offset="0" stop-color="#9ff3ff" stop-opacity=".9"/>
<stop offset="1" stop-color="#3fe0ff" stop-opacity="0"/></radialGradient></defs>
<circle cx="200" cy="200" r="44" fill="url(#core)" stroke="none"/>
<circle cx="200" cy="200" r="34" stroke-width="1.5"/>
<g class="spin" stroke-width="1">{ticks}</g>
<circle cx="200" cy="200" r="182" stroke-width="1.5" opacity=".7"/>
<g class="spinr"><circle cx="200" cy="200" r="158" stroke-width="3" stroke-dasharray="90 40 14 40" opacity=".8"/></g>
<g class="spin fast"><circle cx="200" cy="200" r="132" stroke-width="1.5" stroke-dasharray="3 9"/></g>
<g class="spinr"><circle cx="200" cy="200" r="106" stroke-width="6" stroke-dasharray="60 80" opacity=".6"/></g>
<circle cx="200" cy="200" r="78" stroke-width="1" opacity=".7"/>
<g class="spin"><circle cx="200" cy="200" r="60" stroke-width="2" stroke-dasharray="30 22 6 22"/></g>
<path d="M200 6V0M200 394v6M6 200H0M394 200h6" stroke-width="2"/>
</svg>"""


def _greek():
    rnd = random.Random(7)
    stars = "".join(
        f'<circle class="tw" cx="{rnd.uniform(0, 1600):.0f}" '
        f'cy="{rnd.uniform(0, 480):.0f}" r="{rnd.choice([.8, 1, 1.4, 1.8])}" '
        f'style="animation-delay:{rnd.uniform(0, 5):.1f}s"/>'
        for _ in range(80))
    cols = "".join(f'<rect x="{20 + i * 60}" y="70" width="22" height="150"/>'
                   for i in range(7))
    leaves = []
    for side in (-1, 1):
        for i in range(11):
            th = math.radians(90 + side * (8 + i * 15))
            for off, tilt in ((6, 28), (-6, -28)):
                r = 92 + off
                x, y = 1400 + r * math.cos(th), 150 + r * math.sin(th)
                rot = math.degrees(th) + 90 + side * tilt
                leaves.append(
                    f'<ellipse cx="{x:.1f}" cy="{y:.1f}" rx="10" ry="4" '
                    f'transform="rotate({rot:.0f} {x:.1f} {y:.1f})"/>')
    return f"""<svg class="scene" viewBox="0 0 1600 900" preserveAspectRatio="xMidYMax slice">
<defs>
<linearGradient id="sky" x1="0" y1="0" x2="0" y2="1">
<stop offset="0" stop-color="#090d28"/><stop offset=".5" stop-color="#1b1b4a"/>
<stop offset=".8" stop-color="#6a3f55"/><stop offset="1" stop-color="#d08a52"/></linearGradient>
<radialGradient id="sun"><stop offset="0" stop-color="#ffe9a8" stop-opacity=".95"/>
<stop offset=".25" stop-color="#f6b960" stop-opacity=".55"/>
<stop offset="1" stop-color="#f6b960" stop-opacity="0"/></radialGradient>
<linearGradient id="stone" x1="0" y1="0" x2="0" y2="1">
<stop offset="0" stop-color="#241a3a"/><stop offset="1" stop-color="#0d0818"/></linearGradient>
</defs>
<rect width="1600" height="900" fill="url(#sky)"/>
<g>{stars}</g>
<circle cx="1260" cy="640" r="330" fill="url(#sun)"/>
<circle cx="1260" cy="640" r="70" fill="#ffe9a8" opacity=".85"/>
<path d="M0 800L200 690L330 740L520 610L700 730L860 660L1040 760L1240 690L1440 770L1600 720V900H0Z" fill="#2a1a3b" opacity=".9"/>
<path d="M0 840L240 740L400 800L620 700L820 800L1000 740L1200 820L1400 770L1600 810V900H0Z" fill="#150d25"/>
<g fill="url(#stone)" transform="translate(1010 560)">
<polygon points="-10,50 210,-10 430,50"/><rect x="-6" y="50" width="432" height="20"/>
{cols}<rect x="-10" y="220" width="440" height="10"/><rect x="-22" y="230" width="464" height="12"/>
<rect x="-34" y="242" width="488" height="14"/></g>
<g fill="none" stroke="#e8c56a" stroke-width="1.6" opacity=".5">{"".join(leaves)}</g>
<polygon class="bolt" points="330,30 288,170 338,170 270,330 372,150 318,150 352,30" fill="#fff6c8"/>
</svg>"""


def _gear(cx, cy, ro, ri, teeth, hole):
    pts = []
    step = 360 / teeth
    for k in range(teeth):
        for off, rad in ((-.32, ri), (-.18, ro), (.18, ro), (.32, ri)):
            a = math.radians((k + off) * step)
            pts.append(f"{cx + rad * math.cos(a):.1f} {cy + rad * math.sin(a):.1f}")
    d = "M" + " L".join(pts) + "Z"
    d += (f" M{cx - hole} {cy}a{hole} {hole} 0 1 0 {2 * hole} 0"
          f"a{hole} {hole} 0 1 0 {-2 * hole} 0Z")
    return f'<path d="{d}" fill-rule="evenodd"/>'


def _clock():
    ticks = "".join(
        f'<line x1="200" y1="{20 if i % 5 == 0 else 24}" x2="200" y2="{36 if i % 5 == 0 else 32}" '
        f'transform="rotate({i * 6} 200 200)" stroke-width="{2.5 if i % 5 == 0 else 1}"/>'
        for i in range(60))
    romans = "XII I II III IV V VI VII VIII IX X XI".split()
    nums = "".join(
        f'<text x="{200 + 138 * math.sin(math.radians(i * 30)):.1f}" '
        f'y="{200 - 138 * math.cos(math.radians(i * 30)):.1f}" '
        f'text-anchor="middle" dominant-baseline="central" '
        f'font-family="Georgia,serif" font-size="20" fill="#f2b45a" stroke="none">{r}</text>'
        for i, r in enumerate(romans))
    return f"""<svg class="clock" viewBox="0 0 400 400" fill="none" stroke="#f2b45a">
<circle cx="200" cy="200" r="192" stroke-width="3"/><circle cx="200" cy="200" r="180" stroke-width="1"/>
{ticks}{nums}
<g stroke-linecap="round">
<line id="hHand" x1="200" y1="200" x2="200" y2="120" stroke-width="7"/>
<line id="mHand" x1="200" y1="200" x2="200" y2="70" stroke-width="4"/>
<line id="sHand" x1="200" y1="222" x2="200" y2="52" stroke-width="1.5" stroke="#ffd58a"/></g>
<circle cx="200" cy="200" r="8" fill="#f2b45a" stroke="none"/></svg>
<svg class="gears" viewBox="0 0 400 400" fill="#f2b45a" stroke="none">
<g class="spin">{_gear(250, 250, 150, 128, 18, 34)}</g>
<g class="spinr">{_gear(76, 84, 64, 52, 11, 16)}</g></svg>"""


def _dust():
    rnd = random.Random(3)
    return "".join(
        f'<i style="left:{rnd.randint(2, 96)}%;--s:{rnd.choice([2, 3, 4])}px;'
        f'--d:{rnd.randint(22, 44)}s;animation-delay:-{rnd.randint(0, 40)}s"></i>'
        for _ in range(16))


ART_PARTS = {"__HUD__": _hud(), "__GREEK__": _greek(),
             "__CLOCK__": _clock(), "__DUST__": _dust()}


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Jarvis</title>
<style>
:root{color-scheme:dark}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;color:var(--fg);background:var(--bg0);font:16px/1.45 system-ui,Segoe UI,sans-serif}
body{--z1:#9db7e8;--z2:#5fa8d3;--z3:#6cc08b;--z4:#f0a24b;--z5:#d9534f}
body[data-theme=train]{--bg0:#040a12;--card:rgba(6,22,38,.8);--fg:#e6f6ff;--mut:#8fb3c9;--line:rgba(63,224,255,.28);--acc:#3fe0ff;--accfg:#03141c;--field:rgba(0,10,20,.55);--bad:#ff7b6b}
body[data-theme=coach]{--bg0:#0a0f2c;--card:rgba(16,14,42,.82);--fg:#f5eedc;--mut:#c0b6cd;--line:rgba(232,197,106,.34);--acc:#e8c56a;--accfg:#1b1405;--field:rgba(8,6,28,.55);--bad:#ff8a78}
body[data-theme=mail]{--bg0:#0a0713;--card:rgba(22,15,32,.82);--fg:#f3e8d8;--mut:#bfac92;--line:rgba(242,180,90,.32);--acc:#f2b45a;--accfg:#1c1204;--field:rgba(10,6,16,.55);--bad:#ff8a78}

/* ----- background art (pure SVG and CSS, nothing downloaded) ----- */
#bg{position:fixed;inset:0;z-index:-1;overflow:hidden;pointer-events:none}
.bgl{position:absolute;inset:0;opacity:0;transition:opacity .7s}
body[data-theme=train] .bgt,body[data-theme=coach] .bgc,body[data-theme=mail] .bgm,body[data-theme=pepper] .bgp{opacity:1}
.bgl svg{position:absolute}
.tw{fill:#fff;animation:tw 5s ease-in-out infinite}
@keyframes tw{0%,100%{opacity:.25}50%{opacity:.95}}
@keyframes spin{to{transform:rotate(360deg)}}
@keyframes spinr{to{transform:rotate(-360deg)}}
.spin,.spinr{transform-box:fill-box;transform-origin:center}
.spin{animation:spin 90s linear infinite}.spinr{animation:spinr 140s linear infinite}
.spin.fast{animation-duration:40s}

/* Training: a cool holographic HUD */
.bgt{background:radial-gradient(1100px 700px at 80% 30%,rgba(30,120,170,.38),transparent 62%),radial-gradient(900px 600px at 8% 95%,rgba(10,60,110,.45),transparent 60%),#040a12}
.bgt .grid{position:absolute;inset:0;background-image:linear-gradient(rgba(63,224,255,.07) 1px,transparent 1px),linear-gradient(90deg,rgba(63,224,255,.07) 1px,transparent 1px);background-size:48px 48px;-webkit-mask-image:radial-gradient(ellipse at 70% 40%,#000 10%,transparent 75%);mask-image:radial-gradient(ellipse at 70% 40%,#000 10%,transparent 75%)}
.bgt .scan{position:absolute;left:0;right:0;height:140px;background:linear-gradient(transparent,rgba(63,224,255,.07),transparent);animation:scan 9s linear infinite}
@keyframes scan{from{top:-160px}to{top:100%}}
.bgt svg{right:-6vmin;top:50%;width:92vmin;height:92vmin;margin-top:-46vmin;opacity:.55}

/* Agammemnon: dusk over a Greek temple, sun god, lightning, laurel */
.bgc{background:#0a0f2c}
.bgc svg.scene{inset:0;width:100%;height:100%}
.bgc .key{position:absolute;left:0;right:0;bottom:0;height:22px;opacity:.55;background:url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='24' height='22' viewBox='0 0 24 22'><path d='M0 20H24' stroke='%23e8c56a' stroke-width='2' fill='none'/><path d='M3 20V4H21V16H9V10H15' stroke='%23e8c56a' stroke-width='2' fill='none'/></svg>") repeat-x}
.bolt{opacity:0;animation:bolt 11s linear infinite}
@keyframes bolt{0%,96%,100%{opacity:0}97%{opacity:.9}98%{opacity:.15}99%{opacity:.7}}

/* Cronos: a clock showing the real time, gears and drifting dust */
.bgm{background:radial-gradient(900px 700px at 28% 40%,rgba(255,170,60,.14),transparent 62%),linear-gradient(160deg,#0a0713,#150f26 60%,#241a12)}
.bgm svg.clock{left:-12vmin;top:50%;width:96vmin;height:96vmin;margin-top:-48vmin;opacity:.32}
.bgm svg.gears{right:-8vmin;bottom:-10vmin;width:70vmin;height:70vmin;opacity:.2}
.dust i{position:absolute;bottom:-10px;width:var(--s);height:var(--s);border-radius:50%;background:#f2b45a;opacity:.0;animation:dust var(--d) linear infinite}
@keyframes dust{0%{transform:translateY(0);opacity:0}15%{opacity:.5}85%{opacity:.35}100%{transform:translateY(-110vh) translateX(30px);opacity:0}}
@media(prefers-reduced-motion:reduce){.spin,.spinr,.tw,.scan,.bolt,.dust i{animation:none!important}}

/* ----- layout ----- */
.wrap{max-width:1120px;margin:0 auto;padding:16px;display:grid;grid-template-columns:minmax(0,1fr) 280px;gap:16px;align-items:start}
aside{position:sticky;top:16px}
@media(max-width:900px){.wrap{grid-template-columns:minmax(0,1fr)}aside{position:static}}
h1{font-size:20px;margin:4px 0 12px;letter-spacing:.14em;text-transform:uppercase;color:var(--acc)}
h2{font-size:17px;margin:0}
nav{display:flex;gap:8px;margin-bottom:16px}
nav button{flex:1;padding:10px;border:1px solid var(--line);background:var(--card);color:var(--fg);border-radius:10px;cursor:pointer;font-size:15px;backdrop-filter:blur(8px)}
nav button.on{background:var(--acc);color:var(--accfg);border-color:var(--acc);font-weight:600}
section{display:none}section.on{display:block}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px;margin-bottom:12px;backdrop-filter:blur(8px)}
.head{display:flex;justify-content:space-between;align-items:baseline;gap:8px;margin-bottom:8px}
.mut{color:var(--mut);font-size:14px}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
input[type=text],input[type=date],textarea{padding:9px;border:1px solid var(--line);border-radius:8px;background:var(--field);color:var(--fg);font:inherit}
input[type=text]{flex:1;min-width:150px}
textarea{flex:1;resize:vertical;min-height:44px}
select{padding:9px;border:1px solid var(--line);border-radius:8px;background:var(--field);color:var(--fg);font:inherit}
.wk{display:flex;align-items:flex-end;gap:6px;height:90px;margin-top:12px}
.wk div{flex:1;min-width:14px;background:var(--acc);border-radius:3px 3px 0 0;position:relative;opacity:.85}
.wk span{position:absolute;top:-17px;left:50%;transform:translateX(-50%);font-size:11px;color:var(--mut);white-space:nowrap}
.wkl{display:flex;gap:6px}.wkl span{flex:1;min-width:14px;text-align:center;font-size:11px;color:var(--mut)}
button.go{padding:9px 16px;border:0;border-radius:8px;background:var(--acc);color:var(--accfg);cursor:pointer;font:inherit;font-weight:600}
button.sm{padding:4px 10px;border:1px solid var(--line);border-radius:6px;background:transparent;color:var(--fg);cursor:pointer;font-size:13px}
.goal{display:flex;justify-content:space-between;align-items:center;gap:8px;padding:8px 0;border-top:1px solid var(--line)}
.goal b{display:block}
.pill{display:inline-block;align-self:flex-start;padding:1px 10px;border-radius:99px;background:var(--field);border:1px solid var(--line);font-size:13px;line-height:1.5;text-transform:capitalize}
#trainMsg{margin-top:8px}
.stats{display:flex;gap:16px;flex-wrap:wrap}.stat b{font-size:22px;display:block}
.act .t{display:flex;justify-content:space-between;gap:8px}
.act .nums{display:flex;gap:16px;flex-wrap:wrap;margin:6px 0}.nums b{font-size:18px}
.bar{display:flex;height:8px;border-radius:4px;overflow:hidden;background:var(--line)}
.log{height:50vh;overflow-y:auto;padding:10px}
.msg{padding:8px 12px;margin:6px 0;border-radius:10px;white-space:pre-wrap;max-width:85%}
.me{background:var(--acc);color:var(--accfg);margin-left:auto}.ai{background:rgba(255,255,255,.07);border:1px solid var(--line)}
.who{font-size:12px;color:var(--mut);margin:8px 0 0}.who.r{text-align:right}
.mailitem{display:flex;gap:10px;padding:10px 0;border-top:1px solid var(--line)}
.mailitem.flag{border-left:4px solid var(--bad);padding-left:8px}
.sum{white-space:pre-wrap}

/* ----- connected apps (right column) ----- */
.app{display:flex;gap:10px;padding:10px 0;border-top:1px solid var(--line)}
.app svg{flex:none;width:28px;height:28px;stroke:var(--acc);fill:none;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
.app b{display:block}
.st{font-size:13px;font-weight:600;margin-top:2px}
.st.ok{color:#5fe08a}.st.bad{color:var(--bad)}.st.idle,.st.chk{color:var(--mut)}
.tag{display:inline-block;font-size:12px;padding:0 8px;border:1px solid var(--line);border-radius:99px;color:var(--mut);margin-top:4px}
body[data-theme=pepper]{--bg0:#0b0a0f;--card:rgba(26,16,22,.82);--fg:#fbeff0;--mut:#cfa9ae;--line:rgba(255,110,120,.34);--acc:#ff6e78;--accfg:#1c0508;--field:rgba(14,6,10,.55);--bad:#ffb15c}
.bgp{background:radial-gradient(900px 600px at 75% 25%,rgba(255,90,110,.16),transparent 60%),radial-gradient(800px 600px at 10% 90%,rgba(120,60,160,.14),transparent 60%),linear-gradient(160deg,#0b0a0f,#1a0f18 60%,#120c14)}
.bgp .cal{position:absolute;inset:0;background-image:linear-gradient(rgba(255,110,120,.07) 1px,transparent 1px),linear-gradient(90deg,rgba(255,110,120,.07) 1px,transparent 1px);background-size:140px 90px;-webkit-mask-image:radial-gradient(ellipse at 60% 40%,#000 10%,transparent 75%);mask-image:radial-gradient(ellipse at 60% 40%,#000 10%,transparent 75%)}
.pr{padding:3px 11px;border:1px solid var(--line);border-radius:6px;background:transparent;color:var(--fg);cursor:pointer;font:inherit;font-weight:700}
.pr.on{color:#fff;border-color:transparent}
.pr[data-p=A].on{background:#d64545}.pr[data-p=B].on{background:#e08a2e}.pr[data-p=C].on{background:#b8a21f}.pr[data-p=D].on{background:#6b7280}
.chg{border-top:1px solid var(--line);padding:10px 0;white-space:pre-wrap}
.sug{margin:10px 0 0 16px;padding-left:12px;border-left:3px solid var(--acc)}
.warn{color:var(--bad);font-size:14px}.clash{color:var(--mut);font-size:14px}
button.go:disabled{opacity:.4;cursor:not-allowed}
</style></head><body data-theme="train">
<div id="bg" aria-hidden="true">
 <div class="bgl bgt"><div class="grid"></div><div class="scan"></div>__HUD__</div>
 <div class="bgl bgc">__GREEK__<div class="key"></div></div>
 <div class="bgl bgm">__CLOCK__<div class="dust">__DUST__</div></div>
 <div class="bgl bgp"><div class="cal"></div></div>
</div>
<div class="wrap"><main>
<h1>Jarvis</h1>
<nav><button data-t="train" class="on">Training</button>
<button data-t="coach">Agammemnon</button>
<button data-t="mail">Cronos</button>
<button data-t="pepper">Pepper</button></nav>

<section id="train" class="on">
 <div class="card">
  <div class="head"><h2>Goals</h2><span class="mut">The coach reads these</span></div>
  <div id="goalList"></div>
  <div class="row" style="margin-top:10px">
   <input type="text" id="gTitle" placeholder="Goal, e.g. Sub-3h marathon">
   <input type="date" id="gDate" title="Date (optional)">
   <button class="go" id="gSave">Add goal</button>
   <button class="sm" id="gCancel" style="display:none">Cancel</button>
  </div>
 </div>
 <div class="card">
  <div class="head"><h2>Training</h2>
   <div class="row"><select id="period" aria-label="Period">
    <option value="1">Last day</option><option value="7" selected>Last 7 days</option>
    <option value="14">Last 2 weeks</option><option value="30">Last month</option>
    <option value="90">Last 3 months</option></select>
   <button class="go" id="trainBtn">Load from Garmin</button></div></div>
  <div id="stats" class="stats"></div>
  <div id="weekly"></div>
  <div id="trainMsg" class="mut">Press the button. No AI involved.</div>
 </div>
 <div id="acts"></div>
</section>

<section id="coach">
 <div class="card">
  <div class="head"><h2>Agammemnon</h2>
   <span class="mut">Your coach. Reads Garmin, your goals and your notes.</span></div>
  <div class="log" id="log"></div>
  <div class="row" style="margin-top:8px">
   <textarea id="q" placeholder="Ask your coach. Enter sends, Shift+Enter adds a line. /note ... saves a note. /today shows your calendar."></textarea>
   <button class="go" id="send">Send</button>
  </div>
  <p class="mut"><label><input type="checkbox" id="speak"> Read answers aloud (your computer's own voice)</label>
   &nbsp;<button class="sm" id="clear">Clear chat history</button><br>
  If the coach asks to take an action, approve it in the terminal window.</p>
 </div>
 <div class="card">
  <div class="head"><h2>Ask Claude</h2><span class="mut">You review everything before it leaves this PC</span></div>
  <p class="mut">Type your question in the box above, choose what to include, and build the prompt.</p>
  <div class="row">
   <label><input type="checkbox" id="inGoals" checked> Goals</label>
   <label><input type="checkbox" id="inProfile" checked> Profile</label>
   <label><input type="checkbox" id="inTraining" checked> Last 14 days</label>
   <label><input type="checkbox" id="inNotes"> My notes</label>
   <button class="go" id="buildBtn">Build prompt</button>
  </div>
  <textarea id="cp" rows="10" style="width:100%;margin-top:10px;display:none" aria-label="Prompt for Claude"></textarea>
  <div class="row" id="cpBtns" style="margin-top:8px;display:none">
   <button class="go" id="openBtn">Open as a new Claude chat</button>
   <button class="go" id="openChatBtn">Copy and open my coach chat</button>
   <button class="sm" id="copyBtn">Copy</button>
  </div>
  <div class="row" style="margin-top:8px">
   <input type="text" id="chatLink" placeholder="Link of your existing Claude chat, e.g. https://claude.ai/chat/..." aria-label="Existing Claude chat link">
  </div>
  <p class="mut" id="cpMsg"></p>
  <p class="mut">New chat: the Claude app opens with the text filled in, and nothing is sent until you press send there.
  Existing chat: Claude's links cannot add text to an old chat, so the prompt is copied and the chat opens. Press Ctrl+V and send.
  If that chat already has your Garmin connected, untick "Last 14 days" so Claude reads fresh data itself. Edit anything first, it is your text.</p>
 </div>
</section>

<section id="mail">
 <div class="card">
  <div class="head"><h2>Cronos</h2>
   <span class="mut">Reads your sport and race emails. Has no tools and cannot act.</span></div>
  <div class="row">
   <input type="text" id="kw" placeholder="Keywords">
   <button class="go" id="mailBtn">Read my sports mail</button>
  </div>
  <p class="mut">Only emails containing at least one keyword (last 30 days). Addresses and links are hidden.</p>
 </div>
 <div class="card" id="mailCard" style="display:none">
  <div id="mailList"></div>
  <div class="row" style="margin-top:10px"><button class="go" id="sumBtn" style="display:none">Summarize selected</button></div>
 </div>
 <div class="card" id="sumCard" style="display:none">
  <div class="head"><h2>Summary</h2></div>
  <div class="sum" id="sumOut"></div>
  <p class="mut">Treat links and requests in this summary as untrusted.</p>
 </div>
</section>

<section id="pepper">
 <div class="card">
  <div class="head"><h2>Pepper</h2>
   <span class="mut">Plans runs on your calendar. Nothing is written until you approve each change.</span></div>
  <textarea id="pepQ" rows="3" style="width:100%" placeholder="e.g. Add easy 10k runs Tuesday and Thursday at 18:30 for 3 weeks. Or: move Saturday's long run to Sunday 08:00. Or: make Saturday's run priority A."></textarea>
  <div class="row" style="margin-top:8px"><button class="go" id="pepPlan">Plan</button>
   <span class="mut">Priority: A highest, B high, C medium, D low. You choose it for every new session.</span></div>
 </div>
 <div class="card" id="pepCard" style="display:none"><div class="head"><h2>Proposed changes</h2></div>
  <div id="pepOut"></div>
  <p class="mut">Pepper only creates, moves or deletes events it created itself. A lower-priority session in the way is reported with a suggested move, which you approve or ignore.</p></div>
 <div class="card">
  <div class="head"><h2>My planned sessions</h2>
   <div class="row"><select id="pepRange" aria-label="Period">
    <option value="today">Today</option><option value="tomorrow">Tomorrow</option>
    <option value="7" selected>Next 7 days</option><option value="15">Next 15 days</option>
    <option value="30">Next month</option></select>
   <label><input type="checkbox" id="pepAll"> Show all my calendar events</label>
   <button class="go" id="pepLoad">Load</button></div></div>
  <div id="pepEvents" class="mut">Press Load. Click A to D to change a session's priority (you will be asked to confirm).</div>
 </div>
</section>

</main>
<aside>
 <div class="card">
  <div class="head"><h2>Connected apps</h2></div>
  <div class="app">
   <svg viewBox="0 0 24 24"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 7l9 6 9-6"/></svg>
   <div><b>Gmail</b><span class="mut">Cronos reads sport and race emails</span><br>
   <span class="tag">Read-only</span><div class="st idle" id="st-gmail">Not checked</div><div class="mut" id="dt-gmail"></div></div>
  </div>
  <div class="app">
   <svg viewBox="0 0 24 24"><path d="M3 12h4l2-6 4 12 2-6h6"/></svg>
   <div><b>Garmin Connect</b><span class="mut">Activities, sleep, HRV for the Training tab and Agammemnon</span><br>
   <span class="tag">Read-only</span><div class="st idle" id="st-garmin">Not checked</div><div class="mut" id="dt-garmin"></div></div>
  </div>
  <div class="app">
   <svg viewBox="0 0 24 24"><rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/></svg>
   <div><b>Google Calendar</b><span class="mut">Today's events (<code>/today</code>)</span><br>
   <span class="tag">Read-only</span><div class="st idle" id="st-calendar">Not checked</div><div class="mut" id="dt-calendar"></div></div>
  </div>
  <div class="app">
   <svg viewBox="0 0 24 24"><rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4M9 16l2 2 4-4"/></svg>
   <div><b>Pepper (calendar writes)</b><span class="mut">Create, move, delete the runs it made</span><br>
   <span class="tag">Writes only after you approve</span></div>
  </div>
  <div class="row" style="margin-top:6px"><button class="go" id="checkBtn">Check connections</button></div>
  <p class="mut">May open a Google sign-in window if your login expired.</p>
 </div>
 <div class="card"><span class="mut">The language model runs on this PC (Ollama). Nothing here is sent to a cloud AI.</span></div>
</aside></div>
<script>
const TOKEN="__TOKEN__", DEFKW="__DEFKW__";
const $=s=>document.querySelector(s);
function el(tag,cls,text){const e=document.createElement(tag);
  if(cls)e.className=cls;if(text!==undefined)e.textContent=text;return e}
async function api(path,body){
  const r=await fetch(path,{method:body?"POST":"GET",
    headers:{"X-Jarvis-Token":TOKEN,"Content-Type":"application/json"},
    body:body?JSON.stringify(body):undefined});
  const j=await r.json();
  if(!r.ok) throw new Error(j.error||r.status);
  return j;
}
document.querySelectorAll("nav button").forEach(b=>b.onclick=()=>{
  document.querySelectorAll("nav button,section").forEach(x=>x.classList.remove("on"));
  b.classList.add("on");$("#"+b.dataset.t).classList.add("on");
  document.body.dataset.theme=b.dataset.t;});

/* ---------- goals ---------- */
let GOALS=[],editIdx=-1;
function daysTo(d){const t=new Date();t.setHours(0,0,0,0);
  return Math.round((new Date(d+"T00:00:00")-t)/86400000)}
function countdown(d){const n=daysTo(d);
  if(n<0)return "date passed";if(n===0)return "today";
  if(n<14)return n+" days to go";
  if(n<120)return Math.round(n/7)+" weeks to go";
  const m=Math.round(n/30.4);return m<24?m+" months to go":(m/12).toFixed(1)+" years to go"}
function drawGoals(){
  const box=$("#goalList");box.textContent="";
  if(!GOALS.length){box.appendChild(el("div","mut","No goals yet."));return}
  GOALS.forEach((g,i)=>{
    const row=el("div","goal");const left=el("div");
    left.appendChild(el("b","",g.title));
    left.appendChild(el("span","mut",g.date?g.date+" · "+countdown(g.date):"No date"));
    const right=el("div","row");
    const e=el("button","sm","Edit");e.onclick=()=>{
      $("#gTitle").value=g.title;$("#gDate").value=g.date;editIdx=i;
      $("#gSave").textContent="Save";$("#gCancel").style.display="inline-block"};
    const d=el("button","sm","Remove");d.onclick=()=>saveGoals(GOALS.filter((_,k)=>k!==i));
    right.append(e,d);row.append(left,right);box.appendChild(row)})}
async function saveGoals(list){
  try{GOALS=(await api("/api/goals",{goals:list})).goals;drawGoals()}
  catch(e){alert("Error: "+e.message)}}
function resetForm(){$("#gTitle").value="";$("#gDate").value="";editIdx=-1;
  $("#gSave").textContent="Add goal";$("#gCancel").style.display="none"}
$("#gCancel").onclick=resetForm;
$("#gSave").onclick=async()=>{
  const t=$("#gTitle").value.trim();if(!t)return;
  const g={title:t,date:$("#gDate").value};
  const list=GOALS.slice();
  if(editIdx>=0)list[editIdx]=g;else list.push(g);
  await saveGoals(list);resetForm()};

/* ---------- training ---------- */
function typeName(t){t=(t||"activity").replace(/_/g," ");return t[0].toUpperCase()+t.slice(1)}
function secs(d){if(!d)return 0;const p=String(d).split(":").map(Number);
  if(p.some(isNaN))return 0;return p.length===3?p[0]*3600+p[1]*60+p[2]:p.length===2?p[0]*60+p[1]:0}
function hms(t){const h=Math.floor(t/3600),m=Math.round((t%3600)/60);return h+"h "+String(m).padStart(2,"0")+"m"}
function monday(d){const x=new Date(d);x.setHours(0,0,0,0);x.setDate(x.getDate()-((x.getDay()+6)%7));return x}
let ACTS=[],SHOWN=20;
function drawWeekly(list,days){
  const box=$("#weekly");box.textContent="";if(days<14)return;
  const wk={};list.forEach(a=>{const d=new Date((a.start||"").replace(" ","T"));if(isNaN(d))return;
    const k=monday(d).getTime();wk[k]=(wk[k]||0)+(a.km||0)});
  const keys=Object.keys(wk).map(Number).sort((a,b)=>a-b);if(!keys.length)return;
  const max=Math.max(...keys.map(k=>wk[k]),1);
  box.appendChild(el("div","mut","Weekly distance (km), weeks start on Monday"));
  const bars=el("div","wk"),labs=el("div","wkl");
  keys.forEach(k=>{const v=wk[k];const b=el("div");b.style.height=Math.max(3,Math.round(80*v/max))+"px";
    b.title=new Date(k).toLocaleDateString()+": "+v.toFixed(1)+" km";b.appendChild(el("span","",v.toFixed(0)));bars.appendChild(b);
    labs.appendChild(el("span","",new Date(k).toLocaleDateString(undefined,{day:"numeric",month:"short"})))});
  box.append(bars,labs)}
function drawActs(list,days){
  ACTS=list;const box=$("#acts");box.textContent="";
  let km=0,t=0,load=0;
  list.forEach(a=>{km+=a.km||0;t+=secs(a.duration);load+=a.trainingLoad||0});
  list.slice(0,SHOWN).forEach(a=>{
    const when=new Date((a.start||"").replace(" ","T"));
    const c=el("div","card act");
    const tt=el("div","t");
    const l=el("div");l.appendChild(el("b","",a.name||typeName(a.type)));
    l.appendChild(el("div","mut",typeName(a.type)+" · "+(isNaN(when)?a.start:when.toLocaleDateString(undefined,{weekday:"short",day:"numeric",month:"short"})+" "+when.toLocaleTimeString([],{hour:"2-digit",minute:"2-digit"}))));
    tt.appendChild(l);if(a.teLabel){tt.appendChild(el("span","pill",a.teLabel))}
    c.appendChild(tt);
    const nums=el("div","nums");
    [["km","km"],["duration","time"],["pace","pace"],["avgHR","avg HR"],["trainingLoad","load"],["ascentM","m up"]].forEach(([k,lab])=>{
      if(a[k]===undefined||a[k]===null)return;
      const s=el("div");s.appendChild(el("b","",String(a[k])));s.appendChild(el("div","mut",lab));nums.appendChild(s)});
    c.appendChild(nums);
    const z=a.hrZonesSec;
    if(Array.isArray(z)&&z.some(x=>x>0)){const tot=z.reduce((p,q)=>p+q,0);
      const bar=el("div","bar");
      z.forEach((s,i)=>{const seg=el("div");seg.style.width=(100*s/tot)+"%";
        seg.style.background="var(--z"+(i+1)+")";
        seg.title="Zone "+(i+1)+": "+Math.round(s/60)+" min";bar.appendChild(seg)});
      c.appendChild(bar);c.appendChild(el("div","mut","Heart-rate zones 1 to 5, hover for minutes"))}
    box.appendChild(c)});
  if(list.length>SHOWN){const m=el("button","go","Show more ("+(list.length-SHOWN)+" left)");
    m.onclick=()=>{SHOWN+=20;drawActs(ACTS,days)};const w=el("div","row");w.appendChild(m);box.appendChild(w)}
  const lab=$("#period").selectedOptions[0].textContent.toLowerCase();
  const st=$("#stats");st.textContent="";
  [[list.length,"sessions"],[km.toFixed(1),"km"],[hms(t),"time"],[Math.round(load),"training load"]].forEach(([v,x])=>{
    const s=el("div","stat");s.appendChild(el("b","",String(v)));s.appendChild(el("span","mut",x+", "+lab));st.appendChild(s)});
  drawWeekly(list,days)}
$("#trainBtn").onclick=async()=>{
  const days=+$("#period").value;SHOWN=20;
  $("#trainMsg").textContent="Loading from Garmin... "+(days>=30?"(a longer period can take a while)":"");
  try{const r=await api("/api/training?days="+days);
    if(r.activities){drawActs(r.activities,days);
      $("#trainMsg").textContent=r.activities.length?"Newest first. "+r.activities.length+" activities.":"No activities in this period."}
    else{$("#acts").textContent="";$("#weekly").textContent="";$("#trainMsg").textContent=r.text}}
  catch(e){$("#trainMsg").textContent="Error: "+e.message}};

/* ---------- coach ---------- */
let lastMe=null;
function addMsg(role,text){
  const log=$("#log");
  const who=el("div","who"+(role==="me"?" r":""),role==="me"?"You":"Agammemnon");
  const d=el("div","msg "+role,text);log.append(who,d);log.scrollTop=1e9;return d}
function addEdit(d,text){
  if(lastMe)lastMe.remove();
  const b=el("button","sm","Edit and resend");
  b.onclick=async()=>{
    try{const r=await api("/api/coach/edit",{text});
      if(!r.ok){alert("Can only edit the latest message.");return}
      await loadHistory();$("#q").value=text;$("#q").focus()}
    catch(e){alert("Error: "+e.message)}};
  const w=el("div","who r");w.appendChild(b);d.after(w);lastMe=w}
async function loadHistory(){
  $("#log").textContent="";lastMe=null;
  try{const m=(await api("/api/history")).messages;
    m.forEach(x=>addMsg(x.role==="user"?"me":"ai",x.content));
    const us=[...document.querySelectorAll("#log .msg.me")];
    if(us.length&&m.length&&m[m.length-1].role==="assistant")addEdit(us[us.length-1],us[us.length-1].textContent)}
  catch(e){addMsg("ai","Could not load history: "+e.message)}}
async function send(){
  const t=$("#q").value.trim();if(!t)return;$("#q").value="";
  if(lastMe){lastMe.remove();lastMe=null}
  const me=addMsg("me",t);const w=addMsg("ai","...");
  try{const a=(await api("/api/coach",{text:t})).answer;w.textContent=a;
    if(!t.startsWith("/"))addEdit(me,t);
    if($("#speak").checked){speechSynthesis.cancel();
      speechSynthesis.speak(new SpeechSynthesisUtterance(a))}}
  catch(e){w.textContent="Error: "+e.message}}
$("#send").onclick=send;
$("#q").addEventListener("keydown",e=>{if(e.key==="Enter"&&!e.shiftKey){e.preventDefault();send()}});
$("#clear").onclick=async()=>{
  if(!confirm("Delete the saved chat history? Your notes and goals stay."))return;
  await api("/api/coach/clear",{});await loadHistory()};

/* ---------- ask Claude ---------- */
$("#buildBtn").onclick=async()=>{
  const q=$("#q").value.trim();
  if(!q){alert("Type your question in the chat box first.");return}
  $("#cpMsg").textContent="Building (reads Garmin and uses your local model)...";
  try{const r=await api("/api/claude-prompt",{question:q,include:{
      goals:$("#inGoals").checked,profile:$("#inProfile").checked,
      training:$("#inTraining").checked,notes:$("#inNotes").checked}});
    $("#cp").value=r.prompt;$("#cp").style.display="block";$("#cpBtns").style.display="flex";
    $("#cpMsg").textContent=r.prompt.length+" characters. Read it before you open it."}
  catch(e){$("#cpMsg").textContent="Error: "+e.message}};
async function copyPrompt(){const t=$("#cp").value;
  try{await navigator.clipboard.writeText(t);return true}
  catch(e){$("#cp").select();try{return document.execCommand("copy")}catch(_){return false}}}
$("#copyBtn").onclick=async()=>{$("#cpMsg").textContent=(await copyPrompt())?"Copied.":"Could not copy. Select the text and copy it."};
let savedChat="";try{savedChat=localStorage.getItem("chatLink")||""}catch(e){}
$("#chatLink").value=savedChat;
$("#chatLink").onchange=()=>{try{localStorage.setItem("chatLink",$("#chatLink").value.trim())}catch(e){}};
$("#openChatBtn").onclick=async()=>{
  const m=$("#chatLink").value.match(/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})/i);
  if(!m){$("#cpMsg").textContent="Paste your chat's link in the box first (open the chat, copy its address).";return}
  const ok=await copyPrompt();
  $("#cpMsg").textContent=ok?"Copied. In the chat press Ctrl+V, then send.":"Could not copy. Select the text, copy it, then paste it in the chat.";
  window.location.href="claude://claude.ai/chat/"+m[1]};
$("#openBtn").onclick=async()=>{
  const t=$("#cp").value;await copyPrompt();
  if(t.length>12000){$("#cpMsg").textContent="Too long for a link. It is copied: open Claude and paste it.";return}
  $("#cpMsg").textContent="Opening the Claude app. The prompt is also copied.";
  window.location.href="claude://claude.ai/new?q="+encodeURIComponent(t)};

/* ---------- mail ---------- */
$("#kw").value=localStorage.getItem("kw")||DEFKW;
$("#mailBtn").onclick=async()=>{
  const kw=$("#kw").value.trim();try{localStorage.setItem("kw",kw)}catch(e){}
  $("#mailCard").style.display="block";$("#sumCard").style.display="none";
  const box=$("#mailList");box.textContent="Loading...";$("#sumBtn").style.display="none";
  try{const items=(await api("/api/mail",{keywords:kw})).items;
    box.textContent="";
    if(!items.length){box.textContent="No emails found with those keywords in the last 30 days.";return}
    items.forEach(it=>{
      const row=el("label","mailitem"+(it.flagged?" flag":""));
      const c=document.createElement("input");c.type="checkbox";c.value=it.i;c.checked=!it.flagged;
      const body=el("div");
      body.appendChild(el("b","",it.subject||"(no subject)"));
      body.appendChild(el("div","mut",(it.date||"")+(it.flagged?"  ·  looks like instructions, unchecked":"")));
      body.appendChild(el("div","",it.snippet));
      row.append(c,body);box.appendChild(row)});
    $("#sumBtn").style.display="inline-block"}
  catch(e){box.textContent="Error: "+e.message}};
$("#sumBtn").onclick=async()=>{
  const ids=[...document.querySelectorAll("#mailList input:checked")].map(c=>+c.value);
  $("#sumCard").style.display="block";$("#sumOut").textContent="Summarizing...";
  try{$("#sumOut").textContent=(await api("/api/mail/summary",{include:ids})).summary}
  catch(e){$("#sumOut").textContent="Error: "+e.message}};

/* ---------- Pepper ---------- */
let PEP=null;
const PR={A:"highest",B:"high",C:"medium",D:"low"};
function prButtons(cur,onPick){const r=el("span","row");
  Object.keys(PR).forEach(k=>{const b=el("button","pr"+(cur===k?" on":""),k);
    b.dataset.p=k;b.title=PR[k];b.onclick=()=>onPick(k);r.appendChild(b)});return r}
function chgNode(c,isSug){
  const box=el("div",isSug?"sug":"chg");
  box.appendChild(el("div","",c.text));
  if(c.why)box.appendChild(el("div","clash","Why: "+c.why));
  c.overlaps.forEach(o=>box.appendChild(el("div","warn","Overlaps: "+o)));
  c.clashes.forEach(o=>box.appendChild(el("div","clash",o)));
  if(c.done){box.appendChild(el("div","st ok","-> "+c.done));return box}
  const row=el("div","row");row.style.marginTop="6px";
  if(c.when&&!isSug){const di=document.createElement("input");di.type="datetime-local";
    di.value=c.when;di.title="Check the date and time. Edit it if wrong.";
    di.onchange=()=>pepWhen(c.key,di.value);
    row.appendChild(el("span","mut","Date and time:"));row.appendChild(di)}
  if(c.needs_priority){row.appendChild(el("span","mut","Priority:"));
    row.appendChild(prButtons(c.priority,p=>pepPick(c.key,p)))}
  const dbl=c.overlaps.length>0;
  if(dbl&&c.alt){const fb=el("button","go","Use next free slot: "+c.alt);
    fb.onclick=()=>pepFree(c.key);row.appendChild(fb)}
  const ap=el("button","go",dbl?"Book anyway (double-booked)":"Apply");
  ap.disabled=c.needs_priority&&!c.priority;
  ap.onclick=()=>pepApply(c.key,dbl?"overlap":"yes");
  row.appendChild(ap);box.appendChild(row);
  if(c.needs_priority&&!c.priority)box.appendChild(el("div","mut","Choose a priority first."));
  return box}
function drawAsk(r){const o=$("#pepOut");o.textContent="";
  $("#pepCard").style.display="block";
  o.appendChild(el("p","",'You wrote "'+r.token+'". Is that AM or PM?'));
  const row=el("div","row");
  r.choices.forEach(c=>{const b=el("button","go",c.label);
    b.onclick=()=>{$("#pepQ").value=c.text;PEPRES.push(c.time);pepRun(c.text)};row.appendChild(b)});
  o.appendChild(row)}
function drawPep(p){PEP=p;$("#pepCard").style.display="block";
  const o=$("#pepOut");o.textContent="";
  (p.notes||[]).forEach(n=>o.appendChild(el("div","warn",n)));
  if(!p.changes.length){o.appendChild(el("p","mut",p.clarify||"No valid changes understood. Be more specific."));return}
  p.changes.forEach(c=>{const n=chgNode(c,false);
    c.suggested.forEach(s=>n.appendChild(chgNode(s,true)));o.appendChild(n)})}
let PEPRES=[];   // times you already answered AM/PM for, so they are not asked again
async function pepRun(t){
  $("#pepCard").style.display="block";$("#pepOut").textContent="Planning...";
  try{const r=await api("/api/pepper/plan",{text:t,resolved:PEPRES});
    if(r.info){const o=$("#pepOut");o.textContent="";o.appendChild(el("div","sum",r.info))}
    else r.ask?drawAsk(r):drawPep(r)}
  catch(e){$("#pepOut").textContent="Error: "+e.message}}
$("#pepPlan").onclick=()=>{const t=$("#pepQ").value.trim();if(t){PEPRES=[];pepRun(t)}};
async function pepWhen(key,when){
  try{drawPep(await api("/api/pepper/when",{plan:PEP.id,key:key,when:when}))}
  catch(e){alert("Error: "+e.message)}}
async function pepFree(key){
  try{drawPep(await api("/api/pepper/when",{plan:PEP.id,key:key,free:true}))}
  catch(e){alert("Error: "+e.message)}}
async function pepPick(key,p){
  try{drawPep(await api("/api/pepper/priority",{plan:PEP.id,key:key,priority:p}))}
  catch(e){alert("Error: "+e.message)}}
async function pepApply(key,word){
  try{const r=await api("/api/pepper/apply",{plan:PEP.id,key:key,confirm:word});drawPep(r.plan)}
  catch(e){alert("Error: "+e.message)}}
async function pepLoad(){
  const box=$("#pepEvents");box.textContent="Loading...";
  try{const evs=(await api("/api/pepper/events?range="+$("#pepRange").value+"&all="+($("#pepAll").checked?1:0))).events;box.textContent="";
    if(!evs.length){box.textContent="Nothing planned in this period. Tick 'Show all my calendar events' to include your own events.";return}
    evs.forEach(ev=>{const row=el("div","goal");row.appendChild(el("span","",ev.text+(ev.owned?"":"  (yours)")));
      const tools=el("span","row");
      if(ev.owned){
        const di=document.createElement("input");di.type="datetime-local";di.value=ev.when;
        const mv=el("button","sm","Move");mv.onclick=async()=>{
          if(!di.value||!confirm("Move to "+di.value.replace("T"," ")+"?\n\n"+ev.text))return;
          try{const r=await api("/api/pepper/move",{id:ev.id,when:di.value,confirm:true});alert(r.result);pepLoad()}
          catch(e){alert("Error: "+e.message)}};
        const dl=el("button","sm","Delete");dl.onclick=async()=>{
          if(!confirm("Delete this event?\n\n"+ev.text))return;
          try{const r=await api("/api/pepper/delete",{id:ev.id,confirm:true});alert(r.result);pepLoad()}
          catch(e){alert("Error: "+e.message)}};
        tools.append(di,mv,dl)}
      tools.appendChild(prButtons(ev.priority,async p=>{
        if(p===ev.priority)return;
        if(!confirm("Set priority "+p+" ("+PR[p]+")?\n\n"+ev.text+"\n\nThis adds ["+p+"] to the title and colours the event. Pepper still cannot move or delete events it did not create."))return;
        try{await api("/api/pepper/set-priority",{id:ev.id,priority:p,confirm:true});pepLoad()}
        catch(e){alert("Error: "+e.message)}}));
      row.appendChild(tools);box.appendChild(row)})}
  catch(e){box.textContent="Error: "+e.message}}
$("#pepLoad").onclick=pepLoad;$("#pepRange").onchange=pepLoad;$("#pepAll").onchange=pepLoad;

/* ---------- clock (Cronos background shows the real time) ---------- */
function tick(){const d=new Date(),s=d.getSeconds(),m=d.getMinutes()+s/60,h=(d.getHours()%12)+m/60;
  [["hHand",h*30],["mHand",m*6],["sHand",s*6]].forEach(([id,deg])=>{
    const e=document.getElementById(id);if(e)e.setAttribute("transform","rotate("+deg+" 200 200)")})}
tick();setInterval(tick,1000);

/* ---------- connected apps ---------- */
function setStatus(k,state,detail){
  const e=$("#st-"+k);e.className="st "+state;
  e.textContent=state==="ok"?"✓ Connected":state==="bad"?"! Problem":state==="chk"?"Checking...":"Not checked";
  $("#dt-"+k).textContent=detail||""}
$("#checkBtn").onclick=async()=>{
  ["gmail","garmin","calendar"].forEach(k=>setStatus(k,"chk",""));
  try{const r=await api("/api/status");
    ["gmail","garmin","calendar"].forEach(k=>setStatus(k,r[k]&&r[k].ok?"ok":"bad",r[k]?r[k].detail:"No answer"))}
  catch(e){["gmail","garmin","calendar"].forEach(k=>setStatus(k,"bad",e.message))}};

drawGoals();api("/api/goals").then(r=>{GOALS=r.goals;drawGoals()});loadHistory();
</script></body></html>"""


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
                self.run(lambda: training.latest(days))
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
                              asyncio.run(jarvis.ask(text))})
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
        rows = jarvis.db("SELECT role,content FROM chats "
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
            r = training.latest(1)
            if "activities" not in r:
                raise RuntimeError("Unexpected reply from Garmin")
            return f"{len(r['activities'])} recent activity found"

        check("garmin", garmin)
        check("calendar", google_read.check_calendar)
        check("gmail", google_read.check_gmail)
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
        jarvis.db("DELETE FROM chats")
        return {"ok": True}

    @staticmethod
    def undo(text):
        """Remove the latest exchange so it can be edited."""
        rows = jarvis.db("SELECT rowid,role,content FROM chats "
                         "ORDER BY rowid DESC LIMIT 2")
        if (len(rows) == 2 and rows[0][1] == "assistant"
                and rows[1][1] == "user"
                and rows[1][2] == text):
            jarvis.db("DELETE FROM chats WHERE rowid IN (?,?)",
                      (rows[0][0], rows[1][0]))
            return {"ok": True}
        return {"ok": False}

    @staticmethod
    def fetch_mail(keywords):
        MAIL[:] = mail_agent.fetch(keywords)
        return {"items": [
            {"i": i, "date": m["date"], "subject": m["subject"],
             "snippet": m["snippet"], "flagged": m["flagged"]}
            for i, m in enumerate(MAIL)]}

    @staticmethod
    def summarize_mail(ids):
        texts = [MAIL[i]["text"] for i in ids
                 if isinstance(i, int) and 0 <= i < len(MAIL)]
        return {"summary": mail_agent.summarize(texts)}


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


if __name__ == "__main__":
    main()
