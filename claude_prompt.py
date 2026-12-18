"""Builds a prompt you can paste into Claude.

Purpose: Agammemnon turns your question into a clear request and
adds the context you choose. NOTHING is sent anywhere from here.
You review the text, then open it in the Claude app yourself.
Activity names are left out because they can contain places.
"""
import ollama
import goals
import jarvis
import training

REWRITE = (
    "Rewrite the athlete's message as one clear, specific "
    "request to an expert endurance coach. Keep every fact "
    "and number. Do not add facts. Maximum 3 sentences. "
    "Output only the request.")


def _profile():
    p = jarvis.HERE / "profile.md"
    return p.read_text(encoding="utf-8-sig").strip() \
        if p.exists() else ""


def _training_lines(days):
    r = training.latest(days)
    rows = []
    for a in r.get("activities", []):
        parts = [str(a.get("start", ""))[:10],
                 str(a.get("type", "")).replace("_", " ")]
        for key, lab, unit in (("km", "", " km"),
                               ("duration", "", ""),
                               ("pace", "", ""),
                               ("avgHR", "avg HR ", ""),
                               ("trainingLoad", "load ", "")):
            if a.get(key) is not None:
                parts.append(f"{lab}{a[key]}{unit}")
        if a.get("teLabel"):
            parts.append(str(a["teLabel"]))
        rows.append("- " + ", ".join(p for p in parts if p))
    return "\n".join(rows)


def build(question, inc):
    question = question.strip()[:2000]
    try:
        r = ollama.chat(
            model=jarvis.MODEL,
            messages=[{"role": "system", "content": REWRITE},
                      {"role": "user", "content": question}],
            options={"num_ctx": 4096})  # no tools
        request = (r.message.content or "").strip() or question
    except Exception:
        request = question
    out = ["I'm an endurance athlete and want coaching advice.", ""]
    if inc.get("goals"):
        out += ["My goals:", goals.as_text(), ""]
    if inc.get("profile") and _profile():
        out += ["About me:", _profile(), ""]
    if inc.get("training"):
        rows = _training_lines(14)
        if rows:
            out += ["My last 14 days of training (from Garmin):",
                    rows, ""]
    if inc.get("notes"):
        notes = jarvis.db("SELECT day,note FROM notes "
                          "ORDER BY rowid DESC LIMIT 20")
        if notes:
            out += ["My recent notes:"] + [
                f"- {d}: {n}" for d, n in notes] + [""]
    out += ["My question:", request, "",
            "Be direct. Say what you cannot tell from this data."]
    return "\n".join(out)
