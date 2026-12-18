"""Read-only access to your Google Calendar and Gmail.

Purpose: the only place that talks to Google. It can read and
nothing else. Other files import from here.
"""
import datetime, email.utils, pathlib, re
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

HOME = pathlib.Path.home() / ".jarvis"
BASE = "https://www.googleapis.com/auth/"
SCOPES = [BASE + "calendar.readonly",
          BASE + "gmail.readonly"]

# Hard stop: refuse to run if anyone adds a scope that can
# change, send or delete anything.
if not all(s.endswith(".readonly") for s in SCOPES):
    raise SystemExit("Only .readonly scopes are allowed here.")

DEFAULT_KEYWORDS = ("race marathon triathlon ironman "
                    "training running cycling swim")


def creds():
    tok = HOME / "token.json"
    c = None
    if tok.exists():
        c = Credentials.from_authorized_user_file(
            str(tok), SCOPES)
    if c and c.expired and c.refresh_token:
        try:
            c.refresh(Request())
        except RefreshError:
            c = None  # expired or revoked: sign in again
    if not c or not c.valid:
        c = InstalledAppFlow.from_client_secrets_file(
            str(HOME / "client_secret.json"), SCOPES
        ).run_local_server(port=0)
    tok.write_text(c.to_json())
    return c


def events_between(start, end):
    api = build("calendar", "v3", credentials=creds())
    items = api.events().list(
        calendarId="primary", singleEvents=True,
        orderBy="startTime",
        timeMin=start.isoformat(),
        timeMax=end.isoformat()
    ).execute().get("items", [])
    lines = []
    for e in items:
        t = e["start"].get("dateTime")
        when = t[:10] + " " + t[11:16] if t else \
            e["start"].get("date", "?") + " all day"
        lines.append(f"{when} {e.get('summary', 'busy')}")
    return "\n".join(lines) or "Nothing."


def today_events():
    now = datetime.datetime.now().astimezone()
    start = now.replace(hour=0, minute=0,
                        second=0, microsecond=0)
    return events_between(
        start, start + datetime.timedelta(days=1))


def upcoming_events(days=7):
    now = datetime.datetime.now().astimezone()
    return events_between(
        now, now + datetime.timedelta(days=days))


def redact(text):
    """Hide email addresses, links and long numbers."""
    return re.sub(
        r"\S+@\S+|https?://\S+|\+?\d[\d ]{6,}\d",
        "[hidden]", text)


def keyword_query(keywords):
    """Turn typed keywords into a Gmail search for ANY of them."""
    words = re.findall(r"[\w\-]{2,30}", keywords or "")[:15]
    if not words:
        words = DEFAULT_KEYWORDS.split()
    return "{" + " ".join(words) + "} newer_than:30d"


def sports_mail(keywords=None, n=10):
    """Recent emails that contain your sport keywords.

    Gmail does the matching. Returns date, subject and a short
    preview, all redacted. No sender and no message IDs.
    """
    api = build("gmail", "v1", credentials=creds())
    msgs = api.users().messages()
    found = msgs.list(
        userId="me", maxResults=n,
        q=keyword_query(keywords)).execute()
    out = []
    for i in found.get("messages", []):
        m = msgs.get(userId="me", id=i["id"], format="metadata",
                     metadataHeaders=["Subject", "Date"]
                     ).execute()
        h = {x["name"]: x["value"]
             for x in m.get("payload", {}).get("headers", [])}
        try:
            date = email.utils.parsedate_to_datetime(
                h.get("Date", "")).date().isoformat()
        except (TypeError, ValueError):
            date = ""
        out.append({"date": date,
                    "subject": redact(h.get("Subject", ""))[:150],
                    "snippet": redact(m.get("snippet", ""))})
    return out


def check_calendar():
    """A harmless read to prove the Calendar login works."""
    build("calendar", "v3", credentials=creds()
          ).calendarList().list(maxResults=1).execute()
    return "Read access works"


def check_gmail():
    """A harmless read to prove the Gmail login works."""
    build("gmail", "v1", credentials=creds()
          ).users().getProfile(userId="me").execute()
    return "Read access works"


if __name__ == "__main__":
    print(today_events())
