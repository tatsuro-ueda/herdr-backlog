#!/usr/bin/env python3
"""Backlog: sort the herdr agents sidebar by the mark at the start of each tab name.

Order: 🐞 → 🔴 → 🐝 → 🟡 → 🪲 → 🟢 → 🚪 → unmarked → ⏳ → 🔧. Inside one group the current order is kept.
The bugs (🐞 🐝 🪲) are small jobs: same colour, just above their big one.
Later tabs (⏳) are things you are waiting on: always listed, below the unmarked ones.
Tool tabs (🔧) stay out of the list while they are idle or working, and show up
at the bottom only when they need you (blocked, or done and not yet seen).
A focus tab (🎯) holds one line you want to keep in mind; it is always the first row.

How it works (two herdr features, nothing else):
  1. Every agent pane gets a display token  `backlog = "<group>-<index>"`
     via `herdr pane report-metadata`. Tool panes also get `backlog_tool = "1"`.
  2. An agent view sorted by that token, and filtered to hide quiet tool panes,
     is set with the socket API (`agent.view.set`), which the CLI does not expose yet.

Commands:
  apply    write tokens that changed, make sure the view is set   (startup, events, action)
  off      clear the view and every token                          (action)
  status   print the current order                                 (popup pane)
  fork     fork the focused Claude Code conversation into a new tab (action)
  focus-edit     ask for the focus line and until when, then pin it       (popup pane)
  focus-swap     swap focus lines 1 and 2 (only 2: it becomes 1)          (action)
  focus-watch    keep the focus tab alive, mark it ⏰ when time is up       (runs in the focus tab)
  focus-restore  rebuild the focus tab after a herdr restart               (startup)
  focus-closed   forget the focus when you close its tab by hand          (tab.closed)

Python 3.9+ standard library only.
"""
from __future__ import annotations

import datetime
import fcntl
import json
import os
import re
import shlex
import socket
import subprocess
import sys
import time
import unicodedata
import uuid
from pathlib import Path

SOURCE = "backlog"  # metadata source id and view source id
TOKEN = "backlog"  # token name on each pane
TOOL_TOKEN = "backlog_tool"  # set to "1" on tool panes, cleared on the others
DEFAULT_MARKS = ["🐞", "🔴", "🐝", "🟡", "🪲", "🟢", "🚪"]
DEFAULT_LATER = ["⏳"]
DEFAULT_TOOLS = ["🔧"]
FOCUS_MARK = "🎯"  # the focus tab; not configurable, always first
FOCUS_GROUP = -1
FOCUS_TOKEN_PREFIX = "!!"  # sorts before "00" as a string, so other groups keep their values

HERDR = os.environ.get("HERDR_BIN_PATH", "herdr")
SOCKET = os.environ.get("HERDR_SOCKET_PATH") or str(
    Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "herdr" / "herdr.sock"
)
CONFIG_DIR = Path(os.environ.get("HERDR_PLUGIN_CONFIG_DIR", Path.home() / ".config" / "herdr" / "plugins" / "config" / SOURCE))


def die(msg: str) -> None:
    print(f"backlog: {msg}", file=sys.stderr)
    raise SystemExit(1)


# --- herdr access -------------------------------------------------------------


def cli_json(*args: str) -> dict:
    """Run `herdr <args>` and return the `result` object of its JSON output."""
    proc = subprocess.run([HERDR, *args], capture_output=True, text=True)
    if proc.returncode != 0:
        die(f"`herdr {' '.join(args)}` failed: {(proc.stderr or proc.stdout).strip()[:200]}")
    try:
        return json.loads(proc.stdout).get("result", {})
    except json.JSONDecodeError:
        die(f"`herdr {' '.join(args)}` did not return JSON")
    return {}


def api(method: str, params: dict | None = None) -> dict:
    """One request on the herdr socket (newline-delimited JSON)."""
    req = {"id": f"backlog:{uuid.uuid4().hex[:8]}", "method": method, "params": params or {}}
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(10)
    try:
        sock.connect(SOCKET)
        sock.sendall((json.dumps(req) + "\n").encode())
        buf = b""
        while b"\n" not in buf:
            chunk = sock.recv(65536)
            if not chunk:
                break
            buf += chunk
    except OSError as exc:
        die(f"cannot reach the herdr socket {SOCKET}: {exc}")
    finally:
        sock.close()
    try:
        res = json.loads(buf.split(b"\n")[0].decode())
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        die(f"unreadable reply from the socket: {exc}")
    if "error" in res:
        die(f"{method} failed: {json.dumps(res['error'])}")
    return res.get("result", {})


def write_tokens(pane_id: str, tokens: dict[str, str | None]) -> None:
    """Set (string) or clear (None) several tokens on one pane in one report."""
    args = ["pane", "report-metadata", pane_id, "--source", SOURCE]
    for name, value in tokens.items():
        args += ["--clear-token", name] if value is None else ["--token", f"{name}={value}"]
    proc = subprocess.run([HERDR, *args], capture_output=True, text=True)
    if proc.returncode != 0:
        die(f"cannot write to {pane_id}: {(proc.stderr or proc.stdout).strip()[:200]}")


# --- marks and order ------------------------------------------------------------


def load_list(name: str, default: list[str]) -> list[str]:
    """One entry per line from <config dir>/<name>. Falls back to the default."""
    path = CONFIG_DIR / name
    if not path.exists():
        return default
    items = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            items.append(line)
    return items or default


def load_marks() -> tuple[list[str], list[str], list[str]]:
    """(marks in order, later marks, tool marks). Groups: each mark, unmarked, each later mark, tools."""
    return (
        load_list("marks.txt", DEFAULT_MARKS),
        load_list("later.txt", DEFAULT_LATER),
        load_list("tools.txt", DEFAULT_TOOLS),
    )


def agents_with_labels() -> list[dict]:
    agents = cli_json("agent", "list").get("agents", [])
    labels = {t["tab_id"]: t.get("label", "") for t in cli_json("tab", "list").get("tabs", [])}
    for a in agents:
        a["tab_label"] = labels.get(a.get("tab_id"), "")
    return agents


def name_of(a: dict) -> str:
    return a["tab_label"] or a.get("terminal_title_stripped") or a.get("terminal_title") or ""


def is_tool(a: dict, tools: list[str]) -> bool:
    return not is_focus(a) and name_of(a).lstrip().startswith(tuple(tools))


def is_focus(a: dict) -> bool:
    """Only a tab name counts (a terminal title that happens to start with 🎯 does not)."""
    return (a.get("tab_label") or "").lstrip().startswith(FOCUS_MARK)


def group_of(a: dict, marks: list[str], later: list[str], tools: list[str]) -> int:
    if is_focus(a):
        return FOCUS_GROUP
    if is_tool(a, tools):
        return len(marks) + len(later) + 1
    name = name_of(a).lstrip()
    for i, mark in enumerate(marks):
        if name.startswith(mark):
            return i
    for i, mark in enumerate(later):
        if name.startswith(mark):
            return len(marks) + 1 + i
    return len(marks)


def token_of(a: dict, name: str = TOKEN) -> str | None:
    return (a.get("tokens") or {}).get(name)


def ordered(agents: list[dict], marks: list[str], later: list[str], tools: list[str]) -> list[dict]:
    """Group by mark; inside a group keep the current order (existing token, then list order).
    Focus lines are ordered by their slot (1, then 2)."""
    slots = focus_slot_of_tabs() if any(is_focus(a) for a in agents) else {}
    by_current = sorted(agents, key=lambda a: (token_of(a) is None, token_of(a) or ""))
    return sorted(by_current, key=lambda a: (group_of(a, marks, later, tools), slots.get(a.get("tab_id"), 9) if is_focus(a) else 0))


# A tool pane is listed only while it needs you. `done` means idle and not yet seen.
SHOW = {
    "op": "any",
    "filters": [
        {"op": "not", "filter": {"op": "exists", "field": {"token": TOOL_TOKEN}}},
        {"op": "in", "field": "status", "values": ["blocked", "done"]},
    ],
}
VIEW = {"source": SOURCE, "label": "backlog", "filter": SHOW, "sort": [{"field": {"token": TOKEN}, "order": "asc"}]}


def apply() -> int:
    marks, later, tools = load_marks()
    agents = agents_with_labels()
    changed = 0
    for i, a in enumerate(ordered(agents, marks, later, tools), start=1):
        g = group_of(a, marks, later, tools)
        want = {
            TOKEN: f"{FOCUS_TOKEN_PREFIX if g == FOCUS_GROUP else f'{g:02d}'}-{min(i, 99):02d}",
            TOOL_TOKEN: "1" if is_tool(a, tools) else None,
        }
        diff = {k: v for k, v in want.items() if token_of(a, k) != v}
        if diff:
            write_tokens(a["pane_id"], diff)
            changed += 1
    api("agent.view.set", VIEW)
    print(f"backlog: {len(agents)} agents, {changed} moved")
    return 0


def off() -> int:
    api("agent.view.clear", {"source": SOURCE})
    agents = cli_json("agent", "list").get("agents", [])
    for a in agents:
        mine = {k: None for k in (TOKEN, TOOL_TOKEN) if token_of(a, k) is not None}
        if mine:
            write_tokens(a["pane_id"], mine)
    print(f"backlog: off ({len(agents)} agents back to herdr's default order)")
    return 0


def width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)


def status() -> int:
    marks, later, tools = load_marks()
    print("Backlog order: " + " → ".join([FOCUS_MARK] + marks + ["unmarked"] + later) + " → " + " ".join(tools) + " (hidden until they need you)")
    print(f"marks file: {CONFIG_DIR / 'marks.txt'}   later file: {CONFIG_DIR / 'later.txt'}   tools file: {CONFIG_DIR / 'tools.txt'}\n")
    agents = agents_with_labels()
    rows = ordered(agents, marks, later, tools)
    w = max((width(name_of(a)) for a in rows), default=4)
    for i, a in enumerate(rows, start=1):
        name = name_of(a)
        hidden = is_tool(a, tools) and a.get("agent_status") not in ("blocked", "done")
        note = "  (hidden: " + str(a.get("agent_status")) + ")" if hidden else ""
        print(f"{i:2d}  {name}{' ' * (w - width(name))}  {a['pane_id']:<8}  {token_of(a) or '-'}{note}")
    return 0


# --- focus -----------------------------------------------------------------------
#
# Up to two lines you want to keep in mind ("finish the release notes"), pinned as the first
# row of the agents list. It lives in its own tab, named "🎯 <text> ~HH:MM". A small
# watcher runs in that tab: it keeps the pane listed as an agent (a pane with nothing
# running drops out of the list), and adds ⏰ to the name once the time is up.
# The line itself is stored in the config dir (focus.json), never in this repository.
#
# Only tabs this plugin created are ever touched: their ids are kept in focus.json.
# A tab you named 🎯 yourself is sorted first, but never renamed, typed into or closed.

FOCUS_FILE = CONFIG_DIR / "focus.json"
FOCUS_LOG = CONFIG_DIR / "focus-history.jsonl"
FOCUS_SPACE_FILE = CONFIG_DIR / ".focus-space.json"  # id of the space made for focus-space.txt
FOCUS_AGENT = "focus"  # agent label of the focus pane
FOCUS_SOURCE = "backlog-focus"
FOCUS_COLS = 30  # display columns kept from the text; the sidebar is narrow
FOCUS_DEFAULT_MIN = 60
FOCUS_MAX_MIN = 24 * 60  # longest time given in minutes
FOCUS_MAX_DAYS = 366  # furthest time or day given as a date or weekday
FOCUS_TICK = 30  # seconds between watcher checks
FOCUS_SLOTS = (1, 2)  # up to two focus lines; 1 is listed first
FOCUS_WATCH_VERSION = 7  # raise when the watcher must be restarted to show a line right (2: days ahead, 3: shorter, 4: weekdays.txt, 5: due only, 6: key hint, 7: swap hint)
ZERO_WIDTH = {"‍", "​", "‌", "︎", "️"}


def valid_until(value: object) -> float | None:
    """A finite epoch time within a year or so of now; anything else counts as no time."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value != value or abs(value - time.time()) > (FOCUS_MAX_DAYS + 1) * 86400:
        return None
    return float(value)


def clean_item(raw: object, slot: int) -> dict | None:
    if not isinstance(raw, dict) or not isinstance(raw.get("text"), str) or not raw["text"].strip():
        return None
    item = dict(raw)
    item["slot"] = slot
    item["until"] = valid_until(item.get("until"))
    tabs = item.get("tabs")
    item["tabs"] = [t for t in tabs if isinstance(t, str)] if isinstance(tabs, list) else []
    return item


def focus_load_all() -> list[dict]:
    """The focus lines, slot 1 first. An old single-line focus.json reads as slot 1."""
    try:
        data = json.loads(FOCUS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if isinstance(data, dict) and "items" not in data:
        data = {"items": [dict(data, slot=1)]}
    raw = data.get("items") if isinstance(data, dict) else None
    items = {}
    for entry in raw if isinstance(raw, list) else []:
        slot = entry.get("slot") if isinstance(entry, dict) else None
        if slot in FOCUS_SLOTS and slot not in items:
            item = clean_item(entry, slot)
            if item:
                items[slot] = item
    return [items[s] for s in sorted(items)]


def focus_load(slot: int = 1) -> dict | None:
    return next((i for i in focus_load_all() if i["slot"] == slot), None)


def focus_save_all(items: list[dict]) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    if not items:
        try:
            FOCUS_FILE.unlink()
        except FileNotFoundError:
            pass
        return
    items = sorted(items, key=lambda i: i["slot"])
    data: dict = {"items": items}
    first = next((i for i in items if i["slot"] == 1), None)
    if first:
        # Also at the top level, the pre-0.6 single-line shape: a watcher still running the
        # old code (after an update) keeps reading it instead of deciding the focus is gone.
        data.update({k: first[k] for k in ("text", "set_at", "until", "tabs", "workspace_id") if k in first})
    tmp = FOCUS_FILE.with_name(f".focus.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, FOCUS_FILE)


def focus_put(item: dict | None, slot: int) -> None:
    """Replace one slot (None removes it), keeping the other as it is on disk now."""
    items = [i for i in focus_load_all() if i["slot"] != slot]
    if item is not None:
        items.append(dict(item, slot=slot))
    focus_save_all(items)


def focus_log(event: str, data: dict | None) -> None:
    """Append one line to the history, so a finished focus is not simply lost."""
    keep = {k: v for k, v in (data or {}).items() if k in ("slot", "text", "set_at", "until")}
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        with FOCUS_LOG.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"at": int(time.time()), "event": event, **keep}, ensure_ascii=False) + "\n")
    except OSError:
        pass


def focus_slot_of_tabs() -> dict[str, int]:
    return {t: i["slot"] for i in focus_load_all() for t in i["tabs"]}


def char_width(ch: str) -> int:
    if ch in ZERO_WIDTH or unicodedata.combining(ch) or unicodedata.category(ch) in ("Mn", "Me", "Cf"):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in "WF" else 1


def clip(text: str, cols: int) -> str:
    """Cut `text` to `cols` display columns (CJK counts as 2), ending with … when cut.
    Never cuts between a character and what joins onto it (accents, ZWJ emoji)."""
    text = unicodedata.normalize("NFC", text)
    if sum(char_width(c) for c in text) <= cols:
        return text
    out, used, flag_open = "", 0, False
    for ch in text:
        w = char_width(ch)
        is_flag_half = "\U0001F1E6" <= ch <= "\U0001F1FF"  # a flag is two of these
        joined = w == 0 or (out and out[-1] == "‍") or (is_flag_half and flag_open)
        if not joined and used + (2 if is_flag_half else w) > cols - 1:
            break
        flag_open = is_flag_half and not flag_open
        out, used = out + ch, used + w
    while out and out[-1] == "‍":
        out = out[:-1]
    return out + "…"


def focus_overdue(data: dict, now: float | None = None) -> bool:
    until = data.get("until")
    return until is not None and (now or time.time()) >= until


def focus_label(data: dict, now: float | None = None) -> str:
    """Tab name: only when it is due. The line itself is on the row underneath
    (focus_display), so the narrow first row is not spent on it twice."""
    mark = FOCUS_MARK + ("⏰" if focus_overdue(data, now) else "")
    until = data.get("until")
    if until is not None:
        return f"{mark} ~{until_text(until, now)}"
    return f"{mark} {clip(' '.join(str(data['text']).split()), FOCUS_COLS)}"


DEFAULT_WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
END_OF_DAY = (23, 59)  # a day or weekday given without a time means the end of that day


def weekday_names() -> list[str]:
    """Monday first. weekdays.txt in the config dir (seven lines, e.g. 月 … 日) replaces them."""
    names = load_list("weekdays.txt", DEFAULT_WEEKDAYS)
    return names if len(names) == 7 else DEFAULT_WEEKDAYS


def focus_key(action: str = "focus") -> str:
    """The key bound to backlog.<action> in herdr's config.toml (e.g. `prefix + t`), or "" when none is found.
    A plain text scan of the [[keys.command]] blocks; Python 3.9 has no tomllib."""
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    path = Path(os.environ.get("HERDR_CONFIG_PATH") or base / "herdr" / "config.toml")
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return ""
    for block in re.split(r"(?m)^\s*\[\[keys\.command\]\]\s*$", text)[1:]:
        block = re.split(r"(?m)^\s*\[", block)[0]  # stop at the next table
        if re.search(r'(?m)^\s*command\s*=\s*"backlog\.' + re.escape(action) + '"', block):
            key = re.search(r'(?m)^\s*key\s*=\s*"([^"]+)"', block)
            if key:
                return " + ".join(part.strip() for part in key.group(1).split("+"))
    return ""


def focus_hint() -> str:
    key = focus_key()
    edit = (f"to change it, press {key}" if key else "change or clear it with the backlog.focus action") \
        + "   (Enter twice keeps line 1)"
    swap = focus_key("focus-swap")
    return edit + (f"\n  to swap 1 and 2, press {swap}" if swap else "")


def until_text(until: float, now: float | None = None) -> str:
    """Short form for the tab name, which has room for about 12 columns:
    `17:00` today, `Fri` / `Fri 17:00` within the coming week (the weekday is enough),
    `12/11` / `12/11 17:00` further ahead or already past."""
    lt = time.localtime(until)
    due = datetime.date(lt.tm_year, lt.tm_mon, lt.tm_mday)
    ahead = (due - datetime.date.fromtimestamp(time.time() if now is None else now)).days
    hm = f"{lt.tm_hour:02d}:{lt.tm_min:02d}"
    end_of_day = (lt.tm_hour, lt.tm_min) == END_OF_DAY
    if ahead == 0 and not end_of_day:
        return hm
    day = weekday_names()[lt.tm_wday] if 0 <= ahead <= 6 else f"{lt.tm_mon}/{lt.tm_mday}"
    return day if end_of_day else f"{day} {hm}"


def focus_display(data: dict) -> str:
    """Second line of the row (where the agent name goes): the whole line, herdr cuts it to fit."""
    return " ".join(str(data["text"]).split())[:200]


def parse_minutes(raw: str) -> int | None:
    """'' → None (default), '30' / '90m' / '1.5h' → minutes, anything else → -1."""
    raw = raw.strip().lower().replace(" ", "")
    if not raw:
        return None
    mult = 60 if raw.endswith("h") else 1
    raw = raw[:-1] if raw.endswith(("h", "m")) else raw
    try:
        minutes = float(raw) * mult
        if minutes != minutes:
            return -1
        minutes = int(minutes)
    except (ValueError, OverflowError):
        return -1
    return minutes if 1 <= minutes <= FOCUS_MAX_MIN else -1


_WEEKDAYS = {}
for _i, _names in enumerate((("mon", "monday", "月"), ("tue", "tues", "tuesday", "火"), ("wed", "wednesday", "水"),
                             ("thu", "thur", "thurs", "thursday", "木"), ("fri", "friday", "金"),
                             ("sat", "saturday", "土"), ("sun", "sunday", "日"))):
    for _n in _names:
        _WEEKDAYS[_n] = _i
_TIME_RE = r"(?P<h>\d{1,2})(?::(?P<m>\d{2})|時(?:(?P<jm>\d{1,2})分|(?P<half>半))?)"
_TRAILING_TIME = re.compile(r"^(?P<day>.*?)[\s,]*" + _TIME_RE + r"$")
_FULL_DATE = re.compile(r"^(?P<y>\d{4})(?:[-/]|年)(?P<mo>\d{1,2})(?:[-/]|月)(?P<d>\d{1,2})日?$")
_SHORT_DATE = re.compile(r"^(?P<mo>\d{1,2})(?:/|月)(?P<d>\d{1,2})日?$")
_NEXT = re.compile(r"^(?:next\s*|次の?)")
_NEXT_WEEK = re.compile(r"^来週の?")
PAST_DATE_DAYS = 31  # a date this recently past is a slip, not next year's


def _parse_day(raw: str, today: datetime.date) -> datetime.date | None:
    """`12/4`, `12月4日`, `2026-12-04`, `fri`, `金曜`, `次の金曜`, `today`, `明日` → a date, else None."""
    if raw in ("today", "今日"):
        return today
    if raw in ("tomorrow", "明日"):
        return today + datetime.timedelta(days=1)
    try:
        m = _FULL_DATE.match(raw)
        if m:
            return datetime.date(int(m["y"]), int(m["mo"]), int(m["d"]))
        m = _SHORT_DATE.match(raw)
        if m:
            day = datetime.date(today.year, int(m["mo"]), int(m["d"]))
            if day >= today:
                return day
            if (today - day).days <= PAST_DATE_DAYS:
                return None  # yesterday's date typed by mistake: ask again rather than wait a year
            return datetime.date(today.year + 1, day.month, day.day)
    except ValueError:  # 2/30, or 2/29 moved to a year without it
        return None
    week = _NEXT_WEEK.match(raw)
    nxt = None if week else _NEXT.match(raw)
    name = raw[(week or nxt).end():] if (week or nxt) else raw
    name = re.sub(r"曜日?$", "", name)
    known = {**{n.lower(): i for i, n in enumerate(weekday_names())}, **_WEEKDAYS}
    if name not in known:
        return None
    if week:  # 来週の金曜: that day in the coming Monday-to-Sunday week
        return today + datetime.timedelta(days=7 - today.weekday() + known[name])
    ahead = (known[name] - today.weekday()) % 7  # 0 = today: "by Friday" said on Friday means today
    if nxt and ahead == 0:
        ahead = 7
    return today + datetime.timedelta(days=ahead)


def parse_until(raw: str, now: float | None = None) -> int | None:
    """When the focus line is due, as an epoch time. '' → None (default), unreadable → -1.

    minutes  `30` `90m` `1.5h`           from now, up to a day
    a time   `17:00` `17時` `17時30分`     today, or tomorrow when it has passed
    a day    `12/4` `12月4日` `2026-12-04` `fri` `金曜` `次の金曜` `明日`   the end of that day
    both     `fri 17:00` `12/4 15時`
    """
    now = time.time() if now is None else now
    text = unicodedata.normalize("NFKC", raw).strip().lower()
    text = re.sub(r"\s*(まで|until|by)$", "", text).strip()
    text = re.sub(r"^(until|by)\s+", "", text)
    if not text:
        return None
    minutes = parse_minutes(text)
    if minutes not in (None, -1):
        return int(now + minutes * 60)
    current = datetime.datetime.fromtimestamp(now)
    hour = minute = None
    m = _TRAILING_TIME.match(text)
    if m:
        hour = int(m["h"])
        minute = 30 if m["half"] else int(m["m"] or m["jm"] or 0)
        if hour > 23 or minute > 59:
            return -1
        text = m["day"].strip()
    if text:
        day = _parse_day(text, current.date())
        if day is None:
            return -1
    else:  # a time alone: today, or tomorrow once it has passed
        day = current.date()
        if (hour, minute) <= (current.hour, current.minute):
            day += datetime.timedelta(days=1)
    if hour is None:
        hour, minute = END_OF_DAY
    due = datetime.datetime(day.year, day.month, day.day, hour, minute).timestamp()
    if due <= now or due - now > FOCUS_MAX_DAYS * 86400:
        return -1
    return int(due)


def watcher_panes() -> list[dict]:
    return [p for p in cli_json("pane", "list").get("panes", []) if p.get("agent") == FOCUS_AGENT]


def tab_ids() -> set[str]:
    return {t["tab_id"] for t in cli_json("tab", "list").get("tabs", [])}


def tab_workspace(tab_id: str) -> str | None:
    return next((t.get("workspace_id") for t in cli_json("tab", "list").get("tabs", []) if t.get("tab_id") == tab_id), None)


def context_workspace() -> str | None:
    """The workspace the popup was opened from, if herdr told us."""
    try:
        ctx = json.loads(os.environ.get("HERDR_PLUGIN_CONTEXT_JSON") or "{}")
    except ValueError:
        ctx = {}
    if not isinstance(ctx, dict):
        ctx = {}
    for key in ("workspace_id", "focused_workspace_id"):
        if isinstance(ctx.get(key), str) and ctx[key]:
            return ctx[key]
    for p in cli_json("pane", "list").get("panes", []):
        if p.get("focused"):
            return p.get("workspace_id")
    return None


def start_watcher(pane_id: str, slot: int) -> None:
    """Run the watcher in a pane of a tab this plugin created (never in one of yours)."""
    env = {"HERDR_PLUGIN_CONFIG_DIR": str(CONFIG_DIR), "HERDR_BIN_PATH": HERDR, "HERDR_SOCKET_PATH": SOCKET}
    argv = ["exec", "env", *(f"{k}={v}" for k, v in env.items()),
            sys.executable, str(Path(__file__).resolve()), "focus-watch", pane_id, str(slot)]
    cmd = "clear; " + " ".join(shlex.quote(a) for a in argv)
    proc = subprocess.run([HERDR, "pane", "run", pane_id, cmd], capture_output=True, text=True)
    if proc.returncode != 0:
        die(f"cannot start the focus watcher: {(proc.stderr or proc.stdout).strip()[:200]}")


def watch_file(slot: int) -> Path:
    return CONFIG_DIR / f".watch-{slot}.json"


def watcher_current(pane_id: str, slot: int) -> bool:
    """True when the watcher in this pane runs this version. A watcher keeps the code it
    started with, so after an update an old one would keep renaming the tab its old way."""
    try:
        data = json.loads(watch_file(slot).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and data.get("pane") == pane_id and data.get("version") == FOCUS_WATCH_VERSION


def focus_space_label() -> str:
    """The name of a space of its own for the focus tabs, from focus-space.txt in the config dir
    (one line, e.g. 🎯). Empty: the tabs open in the space the popup was opened from.
    With its own space, a rule in config.toml can hide that space name on the focus rows only."""
    names = load_list("focus-space.txt", [])
    return names[0] if names else ""


def focus_space() -> tuple[str | None, dict | None]:
    """(workspace id, root pane of a space just created) for the focus space, or (None, None) when
    focus-space.txt is not set. A new space comes with a tab of its own; the caller uses it."""
    label = focus_space_label()
    if not label:
        return None, None
    spaces = cli_json("workspace", "list").get("workspaces", [])
    try:
        saved = json.loads(FOCUS_SPACE_FILE.read_text(encoding="utf-8")).get("workspace_id")
    except (OSError, ValueError, AttributeError):
        saved = None
    found = next((w.get("workspace_id") for w in spaces if saved and w.get("workspace_id") == saved), None) \
        or next((w.get("workspace_id") for w in spaces if bare(w.get("label") or "") == bare(label)), None)
    if found:
        if found != saved:
            save_focus_space(found)
        return found, None
    created = cli_json("workspace", "create", "--label", label, "--no-focus")
    space = (created.get("workspace") or {}).get("workspace_id")
    root = created.get("root_pane") or {}
    if not space or not root.get("tab_id") or not root.get("pane_id"):
        if root.get("tab_id"):
            subprocess.run([HERDR, "tab", "close", root["tab_id"]], capture_output=True, text=True)
        die("the new focus space has no tab")
    save_focus_space(space)
    return space, root


def save_focus_space(space: str) -> None:
    try:
        FOCUS_SPACE_FILE.write_text(json.dumps({"workspace_id": space}), encoding="utf-8")
    except OSError:
        pass


def bare(text: str) -> str:
    """The text without invisible characters (variation selectors, joiners) and outer spaces."""
    return "".join(ch for ch in text if ch not in ZERO_WIDTH).strip()


def ensure_focus_tab(item: dict, workspace: str | None = None) -> dict:
    """Make sure exactly one of our tabs shows this focus line, with its watcher running.
    Extra tabs of this slot are closed. Saves the slot with its live tab."""
    slot = item["slot"]
    label = focus_label(item)
    alive = tab_ids()
    ours = [t for t in item.get("tabs", []) if t in alive]
    watched = {p["tab_id"]: p["pane_id"] for p in watcher_panes()}
    keep = next((t for t in ours if t in watched), None) or (ours[0] if ours else None)
    if keep in watched and not watcher_current(watched[keep], slot):
        keep = None  # an old watcher: open a fresh tab, the old one is closed below
    space, root = focus_space() if keep is None or focus_space_label() else (None, None)
    if keep is not None and space and tab_workspace(keep) != space:
        keep = None  # focus-space.txt was set after this tab opened: move it to that space
    if keep is None and root:
        keep, pane_id = root["tab_id"], root["pane_id"]  # the tab the new space came with
        try:
            cli_json("tab", "rename", keep, label)
        except SystemExit:
            subprocess.run([HERDR, "tab", "close", keep], capture_output=True, text=True)
            raise
    elif keep is None:
        ws = space or workspace or item.get("workspace_id") or context_workspace()
        args = ["tab", "create", "--label", label] + (["--workspace", ws] if ws else [])
        created = cli_json(*args)
        keep = (created.get("tab") or {}).get("tab_id")
        pane_id = (created.get("root_pane") or {}).get("pane_id")
    else:
        pane_id = None
    if pane_id:
        if not keep:
            die("the new focus tab has no pane")
        item["tabs"] = [keep]
        focus_put(item, slot)
        start_watcher(pane_id, slot)
    elif keep is None:
        die("the new focus tab has no pane")
    else:
        item["tabs"] = [keep]
        focus_put(item, slot)
        cli_json("tab", "rename", keep, label)
        if keep not in watched:
            pane_id = next((p["pane_id"] for p in cli_json("pane", "list").get("panes", []) if p.get("tab_id") == keep), None)
            if pane_id:
                start_watcher(pane_id, slot)
    for extra in ours:
        if extra != keep:
            subprocess.run([HERDR, "tab", "close", extra], capture_output=True, text=True)
    return item


def close_orphan_watchers() -> None:
    """A watcher whose tab no slot claims (lost in a race) is ours to close."""
    claimed = focus_slot_of_tabs()
    for p in watcher_panes():
        if p["tab_id"] not in claimed:
            subprocess.run([HERDR, "tab", "close", p["tab_id"]], capture_output=True, text=True)


def close_item_tabs(item: dict | None) -> int:
    """Close the tabs of one slot (only tabs this plugin created)."""
    mine = set((item or {}).get("tabs", [])) & tab_ids()
    for tab_id in mine:
        subprocess.run([HERDR, "tab", "close", tab_id], capture_output=True, text=True)
    return len(mine)


def time_left(data: dict, now: float | None = None) -> str | None:
    """`25 min left`, `4 days left`, `time is up`, or None when there is no time."""
    until = data.get("until")
    if until is None:
        return None
    secs = until - (time.time() if now is None else now)
    if secs < 0:
        return "time is up"
    if secs < 86400:
        return f"{int(secs // 60)} min left"
    days = int(secs // 86400)
    return f"{days} day{'s' if days > 1 else ''} left"


def describe(item: dict | None) -> str:
    if not item:
        return "(none)"
    left = time_left(item)
    return item["text"] + ("" if left is None else f"  (until {until_text(item['until'])}, {left})")


def focus_edit() -> int:
    try:
        return focus_edit_inner()
    except SystemExit as exc:
        if exc.code not in (0, None):
            print("\n  something went wrong (see the line above). Press Enter to close.")
            try:
                input()
            except (EOFError, KeyboardInterrupt):
                pass
        return 1 if exc.code not in (0, None) else 0
    except Exception:  # an unexpected error: keep the popup open so it can be read
        import traceback
        text = traceback.format_exc()
        print("\n" + text + "\n  something went wrong (also in focus-error.log). Press Enter to close.")
        try:
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            with (CONFIG_DIR / "focus-error.log").open("a", encoding="utf-8") as fh:
                fh.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text + "\n")
            input()
        except (OSError, EOFError, KeyboardInterrupt):
            pass
        return 1


def prepare_tty() -> None:
    """Make typing Japanese (or any multi-byte text) safe in the popup.
    The popup's terminal erases one byte per Backspace unless IUTF8 is on, which leaves half a
    character behind (fixing an IME conversion did this, and input() crashed). Turn IUTF8 on,
    and read what still arrives broken as U+FFFD instead of crashing."""
    try:
        sys.stdin.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    try:
        import termios
        fd = sys.stdin.fileno()
        flag = getattr(termios, "IUTF8", 0x4000 if sys.platform == "darwin" else 0)  # macOS has it, Python names it only on Linux
        if flag and os.isatty(fd):
            attrs = termios.tcgetattr(fd)
            attrs[0] |= flag
            termios.tcsetattr(fd, termios.TCSANOW, attrs)
    except Exception:  # termios missing, not a tty, a terminal that refuses: keep the default
        pass


UNTIL_HELP = "minutes (30, 90m, 1.5h), a time (17:00), a day (12/4, fri, 金曜, 次の金曜) or both (fri 17:00)"


def ask_until(label: str, default: str) -> int | None:
    while True:
        until = parse_until(input(f"  Until {label} (Enter = {default})> "))
        if until != -1:
            return until
        print(f"  {UNTIL_HELP}; up to {FOCUS_MAX_MIN // 60} hours in minutes, or a time within {FOCUS_MAX_DAYS} days")


def focus_edit_inner() -> int:
    """Up to two focus lines. The same questions every time: line 1, then line 2.
    Enter keeps a line as it is, `-` clears it. Each line is saved as soon as it is answered,
    so stopping at line 2 keeps line 1. Lines left as they are get their tab checked."""
    prepare_tty()
    cur = {i["slot"]: i for i in focus_load_all()}
    print("Focus: up to two lines to keep in mind, pinned at the top of the agents list.\n")
    for slot in FOCUS_SLOTS:
        print(f"  {slot}: {describe(cur.get(slot))}")
    print("\n  Enter = keep   - = clear   (Enter twice skips line 1)")
    print(f"  until: {UNTIL_HELP}\n")
    ws = context_workspace()
    try:
        for slot in FOCUS_SLOTS:
            old = focus_load(slot)  # fresh: a swap (prefix + u) may have run since the popup opened
            text = " ".join(input(f"  Focus {slot}> ").replace("\ufffd", "").split())
            if text == "-":
                if old:
                    focus_log("clear", old)
                    focus_put(None, slot)
                    close_item_tabs(old)
                continue
            if not text and not old:
                continue
            same = old is not None and (not text or text == old["text"])
            until = ask_until(str(slot), "keep the time" if same else f"{FOCUS_DEFAULT_MIN} min")
            if same and until is None:
                ensure_focus_tab(dict(old))  # nothing to change: just make sure its row is there
                continue
            now = time.time()
            if same:
                item = dict(old)
            else:
                if old:
                    focus_log("replace", old)
                item = {"text": text, "set_at": int(now), "tabs": old["tabs"] if old else [], "slot": slot}
            item["until"] = until if until is not None else int(now + FOCUS_DEFAULT_MIN * 60)
            item.setdefault("workspace_id", ws)
            focus_log("set", item)
            ensure_focus_tab(item)
    except (EOFError, KeyboardInterrupt):
        pass
    finally:
        if focus_load_all() or cur:
            apply()  # tab.created sorted before the slot was saved; sort again now
    return 0


def swapped(items: list[dict]) -> tuple[list[dict], list[dict]]:
    """(new slot 1 and 2, items whose tabs are to be closed). Only the line moves (text, set_at,
    until): each tab and its watcher stay with their slot, so a watcher never finds its tab gone
    from its own slot and closes it. Only line 2: it becomes line 1 and its tab is closed."""
    cur = {i["slot"]: i for i in items}
    one, two = cur.get(1), cur.get(2)
    if not two:
        return items, []
    line = ("text", "set_at", "until")
    if not one:
        moved = {k: v for k, v in two.items() if k != "tabs"}
        return [dict(moved, slot=1, tabs=[])], [two]
    new_one = dict(one, **{k: two.get(k) for k in line})
    new_two = dict(two, **{k: one.get(k) for k in line})
    return [new_one, new_two], []


def show_now(item: dict) -> None:
    """Rename the slot's tab and set its row text at once, without touching focus.json
    (the watcher would do the same within FOCUS_TICK seconds)."""
    tabs = set(item.get("tabs", []))
    for tab_id in tabs:
        subprocess.run([HERDR, "tab", "rename", tab_id, focus_label(item)], capture_output=True, text=True)
    for p in watcher_panes():
        if p.get("tab_id") in tabs:
            subprocess.run([HERDR, "pane", "report-metadata", p["pane_id"], "--source", FOCUS_SOURCE,
                            "--display-agent", focus_display(item)], capture_output=True, text=True)


def focus_swap() -> int:
    """Swap focus lines 1 and 2; with only line 2, raise it to line 1. Nothing to do otherwise.
    A lock keeps two quick presses from interleaving (each would write back a stale line)."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    with open(CONFIG_DIR / ".focus.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        items = focus_load_all()
        new, gone = swapped(items)
        if new is items:
            return 0
        focus_log("swap", {"text": " <-> ".join(i["text"] for i in items)})
        if not gone:
            focus_save_all(new)
            for item in new:
                show_now(item)  # tabs stay with their slot: only their names and row text change
        else:
            try:
                # Open line 1's tab first (it saves slot 1 and keeps slot 2 on disk), then drop line 2,
                # so line 2's tab and watcher stay as they are if this fails.
                ensure_focus_tab(dict(new[0]))
                focus_put(None, 2)
            except (SystemExit, Exception) as exc:
                try:
                    with (CONFIG_DIR / "focus-error.log").open("a", encoding="utf-8") as fh:
                        fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} focus-swap: {exc!r}\n")
                except OSError:
                    pass
                return 1
            for item in gone:
                close_item_tabs(item)
    apply()
    return 0


def focus_restore() -> int:
    """At startup: rebuild the focus tabs. herdr may also restore our old tabs as plain
    shells; their ids are in focus.json, so they are reused (or closed) instead of doubled."""
    items = focus_load_all()
    for item in items:
        try:
            ensure_focus_tab(item)
        except (SystemExit, Exception):
            pass  # the message is in the plugin log; still try the other slot
    close_orphan_watchers()
    if items:
        apply()
    return 0


def focus_closed() -> int:
    """On tab.closed: if you closed a focus tab by hand, forget that line too,
    so it does not come back at the next restart. A replaced tab does not count."""
    if not focus_load_all():
        return 0
    time.sleep(1)  # let a replacement (ensure_focus_tab) finish first
    alive = tab_ids()
    for item in focus_load_all():
        if item["tabs"] and not (set(item["tabs"]) & alive):
            focus_log("closed", item)
            focus_put(None, item["slot"])
    return 0


def focus_watch(pane_id: str, slot: int = 1) -> int:
    def report() -> None:
        subprocess.run([HERDR, "pane", "report-agent", pane_id, "--source", FOCUS_SOURCE,
                        "--agent", FOCUS_AGENT, "--state", "idle"], capture_output=True, text=True)

    def show(text: str) -> None:
        subprocess.run([HERDR, "pane", "report-metadata", pane_id, "--source", FOCUS_SOURCE,
                        "--display-agent", text], capture_output=True, text=True)

    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        watch_file(slot).write_text(json.dumps({"pane": pane_id, "version": FOCUS_WATCH_VERSION}), encoding="utf-8")
    except OSError:
        pass
    report()
    while True:
        try:
            data = focus_load(slot)
            if not data:
                print(f"\033[2J\033[H\n  focus {slot} is not set. Press the key bound to backlog.focus to set one.")
                return 0
            pane = cli_json("pane", "get", pane_id).get("pane", {})
            tab_id = pane.get("tab_id")
            if tab_id and data.get("tabs") and tab_id not in data["tabs"]:
                # Another tab took this slot over (two popups at once): leave quietly.
                subprocess.run([HERDR, "tab", "close", tab_id], capture_output=True, text=True)
                return 0
            if pane.get("agent") != FOCUS_AGENT:
                report()
            if pane.get("display_agent") != focus_display(data):
                show(focus_display(data))
            label = focus_label(data)
            tab = cli_json("tab", "get", tab_id).get("tab", {}) if tab_id else {}
            if tab and tab.get("label") != label:
                cli_json("tab", "rename", tab_id, label)
            left = time_left(data)
            due = time.localtime(data["until"]) if left is not None else None
            when = "" if due is None else (
                f"until {weekday_names()[due.tm_wday]} {due.tm_mon}/{due.tm_mday} {due.tm_hour:02d}:{due.tm_min:02d}  "
                + (f"({left})" if left != "time is up" else "⏰ time is up"))
            print(f"\033[2J\033[H\n  {FOCUS_MARK} {slot}  {data['text']}\n\n  {when}\n\n  {focus_hint()}")
        except KeyboardInterrupt:
            return 0
        except (SystemExit, Exception) as exc:  # herdr briefly unavailable (update, handoff): try again
            print(f"\033[2J\033[H\n  waiting for herdr… ({type(exc).__name__})")
        try:
            time.sleep(FOCUS_TICK)
        except KeyboardInterrupt:
            return 0


# --- fork ------------------------------------------------------------------------


def claude_session(pane: dict) -> str | None:
    """The Claude Code session id running in a pane.

    The pane may be showing another session through Claude's agent view, so first look for
    the session whose name is the pane title (Claude Code's own `~/.claude/sessions/*.json`).
    Then the claude process in the pane. Last, what herdr reports (`agent_session`, herdr 0.9.5+):
    it can be stale, keeping the first session of the pane after Claude moved on to a new one.
    """
    sessions = {}
    for path in (Path.home() / ".claude" / "sessions").glob("*.json"):
        try:
            sessions[path.stem] = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            continue
    title = str(pane.get("terminal_title_stripped") or "").strip()
    named = [d.get("sessionId") for d in sessions.values() if title and d.get("name") == title]
    if len(named) == 1:
        return named[0]
    info = cli_json("pane", "process-info", "--pane", pane["pane_id"]).get("process_info", {})
    for proc in info.get("foreground_processes", []):
        if proc.get("name") == "claude" and str(proc.get("pid")) in sessions:
            return sessions[str(proc.get("pid"))].get("sessionId")
    return (pane.get("agent_session") or {}).get("value")


def fork() -> int:
    """Fork the focused Claude Code conversation into a new tab, so it stays in the agents list.

    A fork made inside Claude (a background agent) has no pane, so it never shows up in the
    sidebar. This one gets its own tab: you see it, its status and its mark like any other agent.
    The new tab runs a normal `claude`, so whatever guards your shell puts in front of claude still apply.
    """
    pane_id = os.environ.get("HERDR_PANE_ID") or die("no focused pane")
    pane = cli_json("pane", "get", pane_id).get("pane", {})
    if pane.get("agent") != "claude":
        die(f"the focused pane is not Claude Code (agent: {pane.get('agent')})")
    session = claude_session(pane) or die("cannot find the Claude Code session of the focused pane")
    created = cli_json("tab", "create", "--workspace", pane["workspace_id"], "--cwd", pane["cwd"], "--focus")
    new_tab = (created.get("tab") or {}).get("tab_id")
    new_pane = next((p["pane_id"] for p in cli_json("pane", "list").get("panes", []) if p.get("tab_id") == new_tab), None)
    if not new_pane:
        die("the new tab has no pane")
    proc = subprocess.run([HERDR, "pane", "run", new_pane, f"claude --resume {session} --fork-session"],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        die(f"cannot start claude in the new tab: {(proc.stderr or proc.stdout).strip()[:200]}")
    return 0


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "apply"
    if cmd == "apply":
        return apply()
    if cmd == "off":
        return off()
    if cmd == "status":
        return status()
    if cmd == "fork":
        return fork()
    if cmd == "focus-edit":
        return focus_edit()
    if cmd == "focus-swap":
        return focus_swap()
    if cmd == "focus-restore":
        return focus_restore()
    if cmd == "focus-closed":
        return focus_closed()
    if cmd == "focus-watch" and len(sys.argv) > 2:
        slot = int(sys.argv[3]) if len(sys.argv) > 3 and sys.argv[3] in ("1", "2") else 1
        return focus_watch(sys.argv[2], slot)
    die(f"unknown command '{cmd}' (apply / off / status / fork / focus-edit / focus-swap / focus-watch <pane> / focus-restore / focus-closed)")
    return 1


if __name__ == "__main__":
    sys.exit(main())
