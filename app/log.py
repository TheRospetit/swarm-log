#!/usr/bin/env python3
"""Swarm log: agents append notes to a shared JSONL file; `serve` shows them on localhost.

  log.py add --feature f1c --type decision --status open [--agent implementer] [--ref ID] [-m key=value ...] "text"
  log.py update ID --status resolved [--note "text"]
  log.py list [--status needs_user] [--feature f1c] [--type problem]
  log.py session add --name f1c --feature f1c [--parent ORCH_ID] [--title T] [--plan PATH] (--id SESSION_ID | --cwd DIR)
  log.py session list
  log.py serve [--port 8765]
  log.py close FEATURE... [--text T]   # the batch is merged: full bars, leftovers resolved
  log.py archive              # closed features go to archive/<date>.jsonl.gz; list --archived reads them
  log.py install-hooks        # adds hook.py to ~/.claude/settings.json (keeps a .bak copy)
  log.py chat say THREAD [--critical] "text" | chat agree THREAD "summary" | chat list [THREAD]   # conflict threads

Data live in $SWARM_DIR, or ~/<repo>-swarm/ for the git repo of the current directory.

The file is append-only: an update is a new line that the readers fold into its entry.
"""
import argparse, calendar, csv, fcntl, gzip, re, json, os, subprocess, sys, threading, time, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote


def repo_root(cwd=None):
    """The main checkout of the git repo at cwd (worktrees resolve to it), or None."""
    try:
        common = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=cwd,
                                capture_output=True, text=True, check=True, timeout=5).stdout.strip()
        return Path(common).parent
    except (OSError, subprocess.SubprocessError):
        return None


def data_dir(cwd=None) -> Path:
    """$SWARM_DIR, else ~/<name of the main checkout of the git repo>-swarm (worktrees share it)."""
    if os.environ.get("SWARM_DIR"): return Path(os.environ["SWARM_DIR"]).expanduser()
    root = repo_root(cwd)
    return Path.home() / f"{(root or Path(cwd or Path.cwd())).name}-swarm"


REPO = repo_root()
DATA = data_dir()
PROJECT = DATA.name.removesuffix("-swarm")
LOG = Path(os.environ.get("SWARM_LOG", DATA / "log.jsonl"))
TYPES = ["decision", "problem", "question", "milestone", "test", "merge", "comment", "change_request"]
STATUSES = ["open", "needs_user", "blocked", "resolved"]
HERE = Path(__file__).resolve().parent


def append(record: dict, path: Path = None) -> dict:
    path = path or LOG
    path.parent.mkdir(parents=True, exist_ok=True)
    record.setdefault("ts", time.strftime("%Y-%m-%dT%H:%M:%S"))
    with open(path, "a", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)  # several agents write at once
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def new_entry(feature, type_, status, text, agent="", ref="", metrics=None) -> dict:
    if type_ not in TYPES: raise ValueError(f"type must be one of {TYPES}")
    if status not in STATUSES: raise ValueError(f"status must be one of {STATUSES}")
    if not isinstance(text, str) or not text.strip(): raise ValueError("text is empty")
    return {"op": "add", "id": uuid.uuid4().hex[:8], "feature": feature, "type": type_, "status": status,
            "agent": agent, "ref": ref, "text": text, "metrics": metrics or {}}


def fold(lines) -> list:
    """Entries in order, each with its updates applied and its history of notes."""
    entries, order = {}, []
    for seq, line in enumerate(lines):
        line = line.strip()
        if not line: continue
        try: r = json.loads(line)
        except json.JSONDecodeError: continue  # a half-written line must not break the page
        if r.get("op") == "add" and r.get("id"):
            r["notes"] = []
            r["updated"], r["seq"] = r["ts"], seq
            entries[r["id"]] = r
            order.append(r["id"])
        elif r.get("op") == "update" and r.get("id") in entries:
            e = entries[r["id"]]
            if r.get("status") in STATUSES: e["status"] = r["status"]
            if r.get("note"): e["notes"].append({"ts": r["ts"], "text": r["note"], "agent": r.get("agent", "")})
            e["updated"], e["seq"] = r["ts"], seq
    return [entries[i] for i in order]


def read(path: Path = None) -> list:
    path = path or LOG
    return fold(path.read_text(encoding="utf-8").splitlines()) if path.exists() else []


CONFIG = LOG.parent / "swarm.json"
EVENTS = LOG.parent / "events.jsonl"  # written by hook.py
PROJECTS = Path(os.environ.get("SWARM_PROJECTS", Path.home() / ".claude" / "projects"))  # Claude Code transcripts
ACTIVE_SECONDS = 90  # a transcript written this recently counts as working
RECENT = 2 * 86400  # the band only looks for launched sessions written in the last two days
BAND = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "ponytail" / "band"
_START = (REPO, DATA, PROJECT, LOG, CONFIG, EVENTS)  # the environment of the current folder, overrides included


# Dresses ponytail's board in the log's own colours so it sits flush inside the page, not as a page in a page.
BOARD_SKIN = """<style>
:root, :root * { --bg:#050505 !important; --panel:#0f0f0f !important; --card:#0f0f0f !important; --line:#1f1f1f !important;
  --text:#f2f2f2 !important; --muted:#8a8a8a !important; --track:#151515 !important; color-scheme:dark }
html, body { background:#050505 !important }
.brand { display:none !important }
.app { grid-template-columns:232px minmax(0,1fr) !important }
.side { background:#080808 !important; padding-top:28px !important }
</style>"""


def ponytail_rows() -> dict:
    """The ponytail band ledger (cost, agent time, tokens, tests) of every project, by full session id; the newest row wins."""
    rows = {}
    for f in sorted(BAND.glob("*.csv")):
        try:
            with open(f, encoding="utf-8", newline="") as fh:
                for r in csv.DictReader(fh):
                    sid = r.get("key", "")[:36]
                    if sid: rows[sid] = r
        except OSError:
            continue
    return rows


def plan_tasks(path: str):
    """Titles of the numbered tasks of a plan («1. **Title.**» or «- [x] 1. **Title**»), and how many are ticked
    (None when the plan has no checkboxes). The ticks are the progress: agents need not log it."""
    try: text = Path(path).read_text(encoding="utf-8")
    except OSError: return [], None
    found = re.findall(r"^(?:\s*-\s+\[([ xX])\]\s+)?\d+\.\s+\*\*(.+?)\*\*", text, re.M)
    boxes = [b for b, _ in found if b]
    return [t.rstrip(".") for _, t in found], (sum(b in "xX" for b in boxes) if boxes else None)


def last_action(path: Path) -> str:
    """What the transcript's last assistant message did: a tool name or the start of its text."""
    try:
        with open(path, "rb") as f:
            f.seek(max(0, f.seek(0, 2) - 200_000))
            lines = f.read().decode("utf-8", "ignore").splitlines()
    except OSError:
        return ""
    for line in reversed(lines):
        try: r = json.loads(line)
        except json.JSONDecodeError: continue
        msg = r.get("message") or {}
        if msg.get("role") != "assistant" or not isinstance(msg.get("content"), list): continue
        for part in reversed(msg["content"]):
            if part.get("type") == "tool_use":
                inp = part.get("input") or {}
                detail = inp.get("description") or inp.get("file_path") or inp.get("query") or inp.get("command") or ""
                return f"{part.get('name')}: {detail}"[:160]
            if part.get("type") == "text" and part.get("text", "").strip():
                return part["text"].strip().replace("\n", " ")[:160]
    return ""


def load_config(path: Path = None) -> dict:
    try: return json.loads((path or CONFIG).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError): return {"sessions": []}


def register(session: dict, path: Path = None) -> dict:
    """Add a session to swarm.json, or replace the one with the same name."""
    path = path or CONFIG
    if not session.get("id") and not session.get("cwd"): raise ValueError("give --id or --cwd")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_suffix(".lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # two registrations at once must not drop one
        cfg = load_config(path)
        cfg["sessions"] = [s for s in cfg.get("sessions", []) if s.get("name") != session["name"]] + [session]
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(path)  # readers never see a half-written file
    return session


def _folder_name(cwd: str) -> str:
    """The name Claude Code gives the transcript folder of a working directory."""
    return "".join(c if c.isalnum() or c == "-" else "-" for c in str(Path(cwd).expanduser()))


def transcript(s: dict):
    """The session's transcript: by id, or the newest one of the Claude project of its folder (for app sessions)."""
    if s.get("id"):
        found = next(PROJECTS.glob(f"*/{s['id']}.jsonl"), None)
        if found or not s.get("cwd"): return found
    folder = PROJECTS / _folder_name(s["cwd"])
    return max(folder.glob("*.jsonl"), key=lambda f: f.stat().st_mtime, default=None)


def notify(text: str):
    """A macOS notification (no-op elsewhere): something waits for the user."""
    if sys.platform == "darwin":
        msg = text[:180].replace("\\", "").replace('"', "'")
        subprocess.run(["osascript", "-e", f'display notification "{msg}" with title "Swarm · {PROJECT}" sound name "Glass"'],
                       capture_output=True, timeout=5)


GAP = 300  # seconds without transcript lines that split activity into separate stretches
TS = re.compile(rb'"timestamp":\s*"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)')
_activity = {}  # transcript path -> [offset read so far, segments]; read incrementally


def activity(path: Path) -> list:
    """Stretches [start, end] (epoch s) in which the transcript was being written."""
    off, segs = _activity.get(path, [0, []])
    try:
        with open(path, "rb") as f:
            f.seek(off); chunk = f.read()
    except OSError:
        return segs
    end = chunk.rfind(b"\n") + 1  # leave a half-written last line for the next read
    for line in chunk[:end].splitlines():
        m = TS.search(line)
        if not m: continue
        try: t = calendar.timegm(time.strptime(m.group(1).decode(), "%Y-%m-%dT%H:%M:%S"))  # transcripts are UTC
        except ValueError: continue
        if segs and t - segs[-1][1] <= GAP: segs[-1][1] = max(segs[-1][1], t)
        else: segs.append([t, t])
    _activity[path] = [off + end, segs]
    return segs


def hook_events() -> dict:
    """Hook events by session id, oldest first."""
    by = {}
    try:
        with open(EVENTS, "rb") as f:  # only the tail: the file grows with every turn, and the state is the last event
            start = max(0, f.seek(0, 2) - 200_000); f.seek(start)
            lines = f.read().decode("utf-8", "ignore").splitlines()[1 if start else 0:]
    except OSError:
        lines = []
    for line in lines:
        try: r = json.loads(line)
        except json.JSONDecodeError: continue
        by.setdefault(r.get("sid", ""), []).append(r)
    return by


def hook_state(evs: list, transcript_mtime: float):
    """(state, message) from the last hook event; a newer transcript line means the session moved on."""
    if not evs: return None, ""
    e = evs[-1]
    t = time.mktime(time.strptime(e["ts"], "%Y-%m-%dT%H:%M:%S"))
    if e["event"] == "Notification":
        return ("working", "") if transcript_mtime > t + 5 else ("waiting", e.get("msg", ""))
    if e["event"] in ("Stop", "SessionEnd", "StopFailure"): return "stopped", e.get("msg", "")
    return None, ""


_children = {}  # transcript path -> parent session id from its derived-from line ("" if none)


def launched_by(parent_ids: set, since: float = 0) -> list:
    """Transcripts of sessions launched from one of parent_ids (the app writes a derived-from first line),
    among those written after `since` (a stat is far cheaper than opening every transcript on the machine)."""
    out = []
    for t in PROJECTS.glob("*/*.jsonl"):
        if since:
            try:
                if t.stat().st_mtime < since: continue
            except OSError: continue
        if t not in _children:
            pid = ""
            try:
                with open(t, encoding="utf-8") as f: r = json.loads(f.readline() or "{}")
                if r.get("type") == "derived-from": pid = next((x.get("id", "") for x in r.get("sessions", [])), "")
            except (OSError, json.JSONDecodeError):
                pass
            _children[t] = pid
        if _children[t] in parent_ids: out.append((t, _children[t]))
    return out


def radar() -> dict:
    """Files each worktree branch changed against the base branch (committed or not), and the files two branches share."""
    if not REPO: return {"base": "", "worktrees": [], "overlaps": []}
    git = lambda *a, cwd=REPO: subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, timeout=10).stdout
    base = "origin/main" if git("rev-parse", "--verify", "-q", "origin/main").strip() else "main"
    trees, cur = [], {}
    for line in git("worktree", "list", "--porcelain").splitlines() + [""]:
        if line.startswith("worktree "): cur = {"path": line[9:]}
        elif line.startswith("branch "): cur["branch"] = line[18:]
        elif not line and cur.get("path"):
            trees.append(cur); cur = {}
    out, owners = [], {}
    for w in trees:
        p = w["path"]
        if not Path(p).exists(): continue
        files = set(git("diff", "--name-only", f"{base}...HEAD", cwd=p).splitlines())
        files |= {l[3:].split(" -> ")[-1] for l in git("status", "--porcelain", "-uno", cwd=p).splitlines() if len(l) > 3}
        if not files: continue
        name = w.get("branch") or Path(p).name
        ahead = git("rev-list", "--count", f"{base}..HEAD", cwd=p).strip()
        out.append({"path": os.path.relpath(p, REPO.parent), "dir": os.path.realpath(p), "branch": name, "files": sorted(files),
                    "ahead": int(ahead or 0)})
        for f in files: owners.setdefault(f, []).append(name)
    overlaps = [{"file": f, "branches": b} for f, b in sorted(owners.items()) if len(b) > 1]
    return {"base": base, "worktrees": out, "overlaps": overlaps}


# ---------- conflict chat: sessions that touch the same file talk it over; the user mediates from the page ----------
# chat.jsonl is append-only, one record per line: {thread, ts, kind, agent, dir, text, ...}. kind is open (with members
# and file), file (one more file in dispute), say, agree, critical or status (with status). A member is the worktree
# folder of a session ({dir, name}); the user writes as agent "usuario" with no dir.
CHAT_STATES = ["open", "consensus", "needs_user", "resolved"]
ESCALATE = 6  # agent messages since the last status change before the thread asks the user
USER = "usuario"


def chat_path() -> Path:
    return LOG.parent / "chat.jsonl"


def chat_threads(path: Path = None) -> dict:
    """Threads by id, oldest first, each with members, files, status and every record as a message (with its line seq)."""
    try: lines = (path or chat_path()).read_text(encoding="utf-8").splitlines()
    except OSError: return {}
    threads = {}
    for seq, line in enumerate(lines):
        try: r = json.loads(line)
        except json.JSONDecodeError: continue
        if r.get("kind") == "open" and r.get("thread"):
            threads[r["thread"]] = {"id": r["thread"], "members": r.get("members", []), "files": [], "status": "open",
                                    "messages": [], "since": 0, "ts": r.get("ts", "")}
        t = threads.get(r.get("thread"))
        if not t: continue
        r["seq"] = seq
        if r.get("file") and r["file"] not in t["files"]: t["files"].append(r["file"])
        if r.get("kind") == "status" and r.get("status") in CHAT_STATES:
            t["status"], t["since"] = r["status"], len(t["messages"]) + 1
        t["messages"].append(r); t["updated"] = r.get("ts", "")
    return threads


def _next_status(t: dict):
    """The status the thread's last message moves it to, or None."""
    msgs, st, last = t["messages"], t["status"], t["messages"][-1]
    if last["kind"] == "critical": return None if st == "needs_user" else "needs_user"
    if last["kind"] == "file" and st in ("consensus", "resolved"): return "open"  # a new file in dispute reopens it
    if last["kind"] == "agree":
        agreed = set()
        for m in reversed(msgs):  # agreement counts only after the last thing anyone argued
            if m["kind"] == "agree": agreed.add(m.get("dir"))
            elif m["kind"] not in ("status", "wake"): break
        if {m["dir"] for m in t["members"]} <= agreed: return None if st == "consensus" else "consensus"
    if last["kind"] == "say" and last.get("agent") != USER and st == "consensus": return "open"
    if st == "open" and sum(m["kind"] in ("say", "agree", "critical") and m.get("agent") != USER
                            for m in msgs[t["since"]:]) >= ESCALATE: return "needs_user"
    return None


def chat_post(thread: str, kind: str, text: str, agent: str, dir_: str = "", path: Path = None, **extra) -> dict:
    """Appends a message and the status change it causes (needs_user sends a notification)."""
    path = path or chat_path()
    if kind not in ("open", "file", "say", "agree", "critical", "status"): raise ValueError("bad kind")
    if kind == "status" and extra.get("status") not in CHAT_STATES: raise ValueError(f"status must be one of {CHAT_STATES}")
    if kind != "open" and thread not in chat_threads(path): raise ValueError(f"no thread {thread}")
    rec = append({"thread": thread, "kind": kind, "agent": agent, "dir": dir_, "text": text, **extra}, path)
    new = _next_status(chat_threads(path)[thread])
    if new:
        append({"thread": thread, "kind": "status", "agent": "", "dir": "", "text": "", "status": new}, path)
        if new == "needs_user": notify(f"conflict {thread}: {text or 'needs you'}")
    if kind != "status": _wake_others(thread, dir_, agent, path)
    return rec


CLAUDE = Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude"))  # Claude Code's session registry
WAKE_WAIT = 180  # seconds a woken session has to write in the thread before the user is called


def live_sessions() -> list:
    """Running Claude Code sessions from Claude Code's own registry (~/.claude/sessions/<pid>.json: sessionId, cwd,
    status busy or idle, name, hostSessionId)."""
    out = []
    for f in (CLAUDE / "sessions").glob("*.json"):
        try:
            s = json.loads(f.read_text(encoding="utf-8").rstrip("\x00 \n"))  # it is rewritten in place, sometimes padded
            os.kill(int(s["pid"]), 0)  # still running
        except (OSError, ValueError, KeyError, TypeError):
            continue
        out.append(s)
    return out


def live_session(dir_: str, sessions: list = None):
    """The newest live session working in that worktree, or None."""
    return max((s for s in (live_sessions() if sessions is None else sessions)
                if s.get("cwd") and os.path.realpath(s["cwd"]) == dir_), key=lambda s: s.get("startedAt", 0), default=None)


def busy_orchestrator(sessions: list):
    """The newest busy live session registered in swarm.json as a root that others hang from, or None."""
    cfg = load_config().get("sessions", [])
    roots = {s["id"] for s in cfg if s.get("id") and not s.get("parent")
             and any(c.get("parent") in (s["id"], s.get("name")) for c in cfg)}
    return max((s for s in sessions if s.get("sessionId") in roots and s.get("status") == "busy"),
               key=lambda s: s.get("startedAt", 0), default=None)


def _to_user(thread: str, why: str, path: Path):
    append({"thread": thread, "kind": "status", "agent": "", "dir": "", "status": "needs_user", "text": why}, path)
    notify(f"conflict {thread}: {why}")


def _wake_others(thread: str, dir_: str, agent: str, path: Path):
    """A message only reaches a session before its next tool call, so an idle member (it ended its turn or waits for the
    user) would never see it. A hook cannot wake a session; the orchestrator can, with SendMessage. So a busy orchestrator
    gets a wake record (delivered to it like a message), once per idle member until that member writes again; with no busy
    orchestrator the thread goes to the user. chat_overdue calls the user if the woken member stays silent."""
    t = chat_threads(path)[thread]
    if t["status"] == "resolved": return
    to_user = lambda why: None if t["status"] == "needs_user" else _to_user(thread, why, path)  # it already waits for the user
    sessions = live_sessions()
    for m in t["members"]:
        if m["dir"] == dir_: continue
        s = live_session(m["dir"], sessions)
        if s and s.get("status") == "busy": continue  # it gets the message before its next tool call
        if not s: return to_user(f"{m['name']} is not running and cannot answer")
        last = max([x["seq"] for x in t["messages"] if x.get("dir") == m["dir"] and x["kind"] != "wake"], default=-1)
        if any(x["kind"] == "wake" and x.get("member") == m["dir"] and x["seq"] > last for x in t["messages"]): continue
        orch = busy_orchestrator(sessions)
        if not orch: return to_user(f"{m['name']} is stopped and there is no busy orchestrator to wake it")
        append({"thread": thread, "kind": "wake", "agent": "", "dir": "", "text": "", "to": orch["sessionId"],
                "member": m["dir"], "name": m["name"], "session": s.get("hostSessionId") or s.get("sessionId", "")}, path)


def chat_overdue(path: Path = None):
    """Threads whose woken member has not written within WAKE_WAIT seconds go to the user. Checked lazily, on every
    hook delivery and page refresh: there is no timer."""
    path = path or chat_path()
    for t in chat_threads(path).values():
        if t["status"] in ("needs_user", "resolved", "consensus"): continue
        for w in (x for x in t["messages"] if x["kind"] == "wake"):
            answered = any(x.get("dir") == w["member"] and x["seq"] > w["seq"] for x in t["messages"])
            if not answered and time.time() - time.mktime(time.strptime(w["ts"], "%Y-%m-%dT%H:%M:%S")) > WAKE_WAIT:
                _to_user(t["id"], f"{w['name']} is stopped and did not answer within {WAKE_WAIT // 60} min", path)
                break


def toplevel(cwd) -> str:
    """The real path of the worktree that holds cwd, or ""."""
    try:
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=cwd, capture_output=True, text=True, timeout=5).stdout.strip()
        return os.path.realpath(top) if top else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def member_name(dir_: str) -> str:
    """The registered session of that worktree, else the worktree's folder name."""
    for s in load_config().get("sessions", []):
        if s.get("cwd") and os.path.realpath(s["cwd"]) == dir_: return s["name"]
    return Path(dir_).name


def chat_conflict(file_path: str, cwd: str, path: Path = None) -> list:
    """Before an edit of file_path from cwd: opens a thread with every other worktree that changed that file, or adds the
    file to the one the pair already has. Returns (thread, file relative to the repo) for each thread opened or extended
    (empty when there is no new clash)."""
    top = toplevel(cwd)
    if not top: return []
    rel = os.path.relpath(os.path.realpath(os.path.join(cwd, file_path)), top)
    if rel.startswith(".."): return []
    threads, me, touched = chat_threads(path), member_name(top), []
    for w in radar()["worktrees"]:
        if w["dir"] == top or rel not in w["files"]: continue
        pair = {top, w["dir"]}
        t = next((t for t in threads.values() if {m["dir"] for m in t["members"]} == pair), None)
        if t is None:
            tid = uuid.uuid4().hex[:4]
            chat_post(tid, "open", "", me, top, path, file=rel,
                      members=[{"dir": top, "name": me}, {"dir": w["dir"], "name": member_name(w["dir"])}])
        elif rel not in t["files"]:
            tid = t["id"]; chat_post(tid, "file", "", me, top, path, file=rel)
        else:
            continue
        touched.append((tid, rel))
    return touched


CHAT_HELP = (f"Talk it over briefly: python3 {HERE / 'log.py'} chat say <thread> \"…\" · when you agree on who changes what: "
             f"chat agree <thread> \"summary\" · only if it is irreversible or breaks a shared contract and you cannot agree: "
             f"chat say <thread> --critical \"…\" (the user mediates). Keep working on what is not in dispute; replies reach you on their own.")


def _line(m: dict) -> str:
    who = m.get("agent") or "swarm-log"
    if m["kind"] == "open": return f"  {who} opened it on {m.get('file')}"
    if m["kind"] == "file": return f"  {who} added {m.get('file')}"
    if m["kind"] == "wake": return f"  asked the orchestrator to wake {m.get('name')}"
    if m["kind"] == "status": return f"  → {m.get('status')}" + (f": {m['text']}" if m.get("text") else "")
    return f"  {who}{' (agrees)' if m['kind'] == 'agree' else ' (CRITICAL)' if m['kind'] == 'critical' else ''}: {m.get('text', '')}"


def chat_hint(tids) -> str:
    return f"Reply: python3 {HERE / 'log.py'} chat say|agree {'|'.join(sorted(tids))} \"…\""


def chat_inbox(key: str, top: str, path: Path = None, notices: dict = None) -> str:
    """What `key` (a session id) has not seen yet of the threads of its worktree, written by others, after `notices`
    ({thread: line} from chat_conflict); "" if nothing. A cursor per session (line count of chat.jsonl) makes each message
    arrive once; the instructions come with a session's first word of each thread, later ones get a one-line hint."""
    path = path or chat_path()
    if path.exists(): chat_overdue(path)
    if not top or not path.exists(): return "\n".join(list(notices.values()) + [CHAT_HELP]) if notices else ""
    cur_file = path.with_name("chat-cursors.json")
    with open(path.with_name("chat.lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # two hooks of one session must not both deliver the same lines
        try: cursors = json.loads(cur_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError): cursors = {}
        threads, since, out, tids = chat_threads(path), cursors.get(key, 0), list((notices or {}).values()), set(notices or {})
        for t in threads.values():
            members = {m["dir"]: m["name"] for m in t["members"]}
            for w in (m for m in t["messages"] if m["kind"] == "wake" and m.get("to") == key and m["seq"] >= since):
                out.append(f"swarm-log · conflict thread {t['id']}: {w['name']} is idle with an unanswered message. Wake it with "
                           f"SendMessage to {w['session']}: \"run python3 {HERE / 'log.py'} chat list {t['id']}\".")
            if top not in members: continue
            if t["status"] == "resolved" and key not in cursors: continue  # a new session skips threads closed before it
            new = [m for m in t["messages"] if m["seq"] >= since and m.get("dir") != top and m["kind"] != "wake"]
            if new:
                others = ", ".join(n for d, n in members.items() if d != top)
                out.append(f"swarm-log · conflict thread {t['id']} with {others} on {', '.join(t['files'])} [{t['status']}]")
                out += [_line(m) for m in new]; tids.add(t["id"])
        cursors[key] = max([m["seq"] for t in threads.values() for m in t["messages"]], default=-1) + 1
        helped = set(cursors.get(f"{key}:help", []))
        if tids: out.append(CHAT_HELP if tids - helped else chat_hint(tids))
        cursors[f"{key}:help"] = sorted(helped | tids)
        cur_file.write_text(json.dumps(cursors), encoding="utf-8")
    return "\n".join(out)


_meta = {}  # transcript dir -> (cwd, environment name, repo path); transcript path -> first prompt


def _head(path: Path, n=60) -> list:
    try:
        with open(path, encoding="utf-8", errors="ignore") as f: return [l for _, l in zip(range(n), f)]
    except OSError: return []


def env_of(folder: Path):
    """(name, repo) of the project a Claude transcript folder belongs to: the main checkout of its cwd's git repo
    (worktrees included), else the folder itself; None for the home folder and scratch or tmp folders."""
    if folder in _meta: return _meta[folder]
    cwd = ""
    for t in sorted(folder.glob("*.jsonl"), key=lambda f: f.stat().st_mtime, reverse=True)[:3]:
        try:
            with open(t, "rb") as f: cwds = re.findall(rb'"cwd":\s*"([^"]+)"', f.read(1_000_000))
        except OSError: cwds = []
        cwds = [c.decode("utf-8", "ignore") for c in cwds]  # a session can start elsewhere and cd: the folder name says where it lives
        cwd = next((c for c in cwds if _folder_name(c) == folder.name), cwds[0] if cwds else "")
        if cwd: break
    root = repo_root(cwd) if cwd and Path(cwd).is_dir() else None
    if not root and cwd and not Path(cwd).is_dir():  # a removed worktree: its repo is the path before the worktrees folder
        guess = Path(re.split(r"-worktrees/|/\.claude/worktrees/", cwd)[0])
        root = guess if (guess / ".git").exists() else None
    if not root and cwd and Path(cwd).is_dir() and Path(cwd) != Path.home() and not re.search(r"^/(private/)?tmp/|/scratch", cwd):
        root = Path(cwd)  # a project folder without git: no radar, the rest works
    _meta[folder] = (root.name, root) if root else None
    return _meta[folder]


def environments() -> dict:
    """Name -> repo path of every project with Claude transcripts or a swarm log; the one served at start comes first."""
    envs = {PROJECT: REPO}
    for d in sorted(Path.home().glob("*-swarm")):
        name = d.name.removesuffix("-swarm")
        envs.setdefault(name, Path.home() / name if (Path.home() / name / ".git").exists() else None)
    for folder in sorted(PROJECTS.glob("*/")):
        e = env_of(folder)
        if e: envs.setdefault(*e)
    return envs


def use_env(name: str) -> bool:
    """Points the module's paths at another environment; False if it is unknown. The server holds a lock around it."""
    global REPO, DATA, PROJECT, LOG, CONFIG, EVENTS
    if name == _START[2]:
        REPO, DATA, PROJECT, LOG, CONFIG, EVENTS = _START
        return True
    envs = environments()
    if name not in envs: return False
    REPO, DATA, PROJECT = envs[name], Path.home() / f"{name}-swarm", name
    LOG = DATA / "log.jsonl"; CONFIG = DATA / "swarm.json"; EVENTS = DATA / "events.jsonl"
    return True


def first_prompt(t: Path) -> str:
    """The start of the session's first user message, as its title."""
    if t not in _meta:
        _meta[t] = ""
        for line in _head(t, 200):
            try: r = json.loads(line)
            except json.JSONDecodeError: continue
            c = (r.get("message") or {}).get("content") if r.get("type") == "user" else None
            if isinstance(c, list): c = next((p.get("text", "") for p in c if p.get("type") == "text"), "")
            if isinstance(c, str) and c.strip() and not c.lstrip().startswith("<"):
                _meta[t] = c.strip().replace("\n", " ")[:80]; break
    return _meta[t]


def unregistered(known: set, since: float) -> list:
    """Sessions of this environment written after `since` that nobody registered: (transcript, parent id or "")."""
    mine = [t for f in PROJECTS.glob("*/") if (env_of(f) or ("",))[0] == PROJECT for t in f.glob("*.jsonl")]
    mine = [t for t in mine if t not in known and t.exists() and t.stat().st_mtime >= since]
    ids = {t.stem for t in mine} | {t.stem for t in known}
    launched_by(set())  # fills _children for the derived-from lines
    return [(t, _children.get(t, "") if _children.get(t, "") in ids else "") for t in mine]


def graph(light=False) -> dict:
    """Nodes (sessions from swarm.json and their subagents found on disk) and edges, with state and tasks.
    light skips the transcript scans (segments, last action) that only the page draws."""
    seg = (lambda p: []) if light else activity
    act = (lambda p: "") if light else last_action
    cfg = load_config()
    entries, now, nodes, band, hooks = read(), time.time(), [], ponytail_rows(), hook_events()
    sessions = list(cfg.get("sessions", []))
    known = {transcript(s) for s in sessions} - {None}
    roots = {s["id"] for s in sessions if s.get("id") and not s.get("parent")}
    for t, pid in launched_by(roots, since=now - RECENT if light else 0):  # sessions an orchestrator launched but nobody registered
        if t not in known:
            sessions.append({"id": t.stem, "name": t.parent.name.split("-worktrees-")[-1][:24], "parent": pid, "feature": ""})
            known.add(t)
    if not light:  # every recent session of the environment shows, registered or not (the band keeps to batches)
        for t, pid in unregistered(known, now - RECENT):
            wt = t.parent.name.partition("-worktrees-")[2]  # a worktree session is named by its worktree
            sessions.append({"id": t.stem, "name": (wt or f"{PROJECT}·{t.stem[:4]}")[:24],
                             "title": first_prompt(t), "parent": pid, "feature": ""})
    for s in sessions:
        found = transcript(s)
        sid = s.get("id") or (found.stem if found else s["name"])
        age = now - found.stat().st_mtime if found else None
        feature = s.get("feature", "")
        tasks, ticked = plan_tasks(s["plan"]) if s.get("plan") else (s.get("steps", []), None)
        fm = {}
        for e in entries:
            if e["feature"] == feature: fm.update(e.get("metrics", {}))
        total = int(fm.get("tasks_total") or len(tasks) or 0)
        done = ticked if ticked is not None else int(fm.get("tasks_done") or 0)
        hstate, hmsg = hook_state(hooks.get(sid, []), found.stat().st_mtime if found else 0)
        nodes.append({"id": sid, "name": s.get("name", sid[:8]), "title": s.get("title", ""), "kind": "session",
                      "parent": s.get("parent", ""), "feature": feature,
                      "working": hstate != "waiting" and hstate != "stopped" and age is not None and age < ACTIVE_SECONDS,
                      "state": hstate or "", "state_msg": hmsg, "segments": seg(found) if found else [],
                      "last_seen": round(age) if age is not None else None, "last_action": act(found) if found else "",
                      "done": done, "total": total, "tasks": tasks,
                      "cost": band.get(sid, {}).get("cost_usd", ""), "agent_min": band.get(sid, {}).get("agent_minutes", ""),
                      "tokens": band.get(sid, {}).get("tokens_total", ""), "tests": band.get(sid, {}).get("tests", ""),
                      "model": band.get(sid, {}).get("model", ""),
                      "open": [{"type": e["type"], "status": e["status"], "text": e["text"][:240]}
                               for e in entries if e["feature"] == feature and e["status"] != "resolved"][-6:]})
        if found:
            for meta in sorted((found.parent / found.stem / "subagents").glob("agent-*.meta.json")):
                try: m = json.loads(meta.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError): continue
                tr = meta.with_name(meta.name.replace(".meta.json", ".jsonl"))
                sub_age = now - tr.stat().st_mtime if tr.exists() else None
                nodes.append({"id": meta.name[6:-10], "name": m.get("agentType", "agente"), "title": m.get("description", ""),
                              "kind": "subagent", "parent": sid, "model": m.get("model", ""), "feature": feature,
                              "working": not m.get("finished") and sub_age is not None and sub_age < ACTIVE_SECONDS,
                              "finished": bool(m.get("finished")), "segments": seg(tr) if tr.exists() else [], "last_seen": round(sub_age) if sub_age is not None else None,
                              "last_action": act(tr) if tr.exists() else ""})
    # a parent given by name (or by a cwd-registered session) points at that session's node
    by_name = {n["name"]: n["id"] for n in nodes if n["kind"] == "session"}
    for n in nodes:
        if n["parent"] in by_name: n["parent"] = by_name[n["parent"]]
    return {"nodes": nodes, "project": PROJECT}


ENV_LOCK = threading.Lock()  # the environment lives in module globals: one request at a time switches and reads them
START_ENV = None  # the environment `serve` started in


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body: bytes, ctype="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _foreign(self, post=False) -> bool:
        """True (and answers 403) for a request another website made: a wrong Host is DNS rebinding,
        a POST from another Origin is a page writing into the log that the agents then read."""
        port = self.server.server_address[1]
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        bad = self.headers.get("Host", "") not in hosts or (post and self.headers.get("Origin") not in {f"http://{h}" for h in hosts})
        if bad: self._send(403, b'{"error": "forbidden"}')
        return bad

    def _env(self) -> bool:
        """Switches to ?env=… (default: the one served at start); False (and answers 404) if it is unknown."""
        q = dict(p.partition("=")[::2] for p in self.path.partition("?")[2].split("&") if p)
        name = unquote(q.get("env", "")) or START_ENV
        if not name or os.environ.get("SWARM_DIR") or use_env(name): return True  # SWARM_DIR pins one log
        self._send(404, b'{"error": "unknown environment"}')
        return False

    def do_GET(self):
        if self._foreign(): return
        with ENV_LOCK:
            if self._env(): self._get()

    def do_POST(self):
        if self._foreign(post=True): return
        with ENV_LOCK:
            if self._env(): self._post()

    def _get(self):
        self.path = self.path.split("?")[0]  # ?node=… is for the page, not the server
        if self.path == "/":
            self._send(200, (HERE / "index.html").read_bytes(), "text/html")
        elif self.path == "/logo.svg":
            self._send(200, (HERE / "logo.svg").read_bytes(), "image/svg+xml")
        elif self.path == "/board":  # ponytail's own board, served beside the log
            board = BAND / "board.html"
            html = board.read_text(encoding="utf-8") if board.exists() else ('<body style="background:#050505;color:#8a8a8a;font:14px system-ui;padding:40px">'
                                                                  '<p>No ponytail board on this machine.</p><p>Install <a style="color:#7c8cff" target="_blank" '
                                                                  'href="https://github.com/DietrichGebert/ponytail">ponytail</a> to see the cost, time and tokens of each session here.</p></body>')
            self._send(200, html.replace("</head>", BOARD_SKIN + "</head>", 1).encode(), "text/html")
        elif self.path == "/api/chat":
            chat_overdue()
            self._send(200, json.dumps({"threads": list(chat_threads().values()), "escalate": ESCALATE}, ensure_ascii=False).encode())
        elif self.path == "/api/radar":
            self._send(200, json.dumps(radar(), ensure_ascii=False).encode())
        elif self.path == "/api/graph":
            self._send(200, json.dumps(graph(), ensure_ascii=False).encode())
        elif self.path == "/api/archive":
            self._send(200, json.dumps(read_archive(), ensure_ascii=False).encode())
        elif self.path == "/api/envs":
            self._send(200, json.dumps({"envs": list(environments()), "default": START_ENV}, ensure_ascii=False).encode())
        elif self.path == "/api/log":
            self._send(200, json.dumps({"entries": read(), "types": TYPES, "statuses": STATUSES, "project": PROJECT}, ensure_ascii=False).encode())
        else:
            self._send(404, b"{}")

    def _post(self):
        self.path = self.path.split("?")[0]
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            if self.path == "/api/add":
                rec = append(new_entry(body.get("feature", ""), body.get("type", "comment"), body.get("status", "open"),
                                       body.get("text", ""), "usuario", body.get("ref", "")))
            elif self.path == "/api/update":
                if body.get("status") and body["status"] not in STATUSES: raise ValueError("bad status")
                rec = append({"op": "update", "id": body["id"], "status": body.get("status", ""),
                              "note": body.get("note", ""), "agent": "usuario"})
            elif self.path == "/api/chat":  # the user mediates: a message, a status, or both
                rec = {}
                if str(body.get("text", "")).strip(): rec = chat_post(body["thread"], "say", body["text"].strip(), USER)
                if body.get("status"): rec = chat_post(body["thread"], "status", "", USER, status=body["status"])
                if not rec: raise ValueError("text is empty")
            else:
                return self._send(404, b"{}")
            self._send(200, json.dumps(rec, ensure_ascii=False).encode())
        except (ValueError, KeyError, json.JSONDecodeError) as e:
            self._send(400, json.dumps({"error": str(e)}).encode())

    def log_message(self, *_):  # quiet
        pass


def close(feature: str, text: str, agent: str = "", path: Path = None) -> dict:
    """Closes a feature: resolves what is still open in it (a merged batch leaves nothing to answer)
    and adds a resolved milestone with closed=1, which the page shows as a full bar."""
    for e in read(path):
        if e["feature"] == feature and e["status"] != "resolved":
            append({"op": "update", "id": e["id"], "status": "resolved", "note": "closed with the batch", "agent": agent}, path)
    return append(new_entry(feature, "milestone", "resolved", text, agent, metrics={"closed": 1}), path)


def archive(path: Path = None) -> tuple:
    """Moves the closed features (log.py close) out of the live log into archive/<date>.jsonl.gz.
    The log is rewritten in place under its lock, so an agent appending meanwhile waits and loses nothing."""
    path = path or LOG
    if not path.exists(): return 0, None
    with open(path, "r+", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        lines = f.read().splitlines()
        entries = fold(lines)
        closed = {e["feature"] for e in entries if e.get("metrics", {}).get("closed")}
        gone = {e["id"] for e in entries if e["feature"] in closed}
        old = [l for l in lines if l.strip() and _id(l) in gone]
        if not old: return 0, None
        out = path.parent / "archive" / f"{time.strftime('%Y-%m-%d')}.jsonl.gz"
        out.parent.mkdir(exist_ok=True)
        with gzip.open(out, "at", encoding="utf-8") as z: z.write("\n".join(old) + "\n")  # gzip members append
        keep = [l for l in lines if l.strip() and _id(l) not in gone]
        f.seek(0); f.truncate(); f.write("".join(l + "\n" for l in keep)); f.flush()
    (path.parent / "cursors.json").unlink(missing_ok=True)  # line counts changed: readers start over once
    return len(gone), out


def _id(line: str) -> str:
    try: return json.loads(line).get("id", "")
    except json.JSONDecodeError: return ""


def read_archive(path: Path = None) -> list:
    """Every archived entry, oldest file first."""
    lines = []
    for z in sorted(((path or LOG).parent / "archive").glob("*.jsonl.gz")):
        with gzip.open(z, "rt", encoding="utf-8") as f: lines += f.read().splitlines()
    return fold(lines)


def summary() -> dict:
    """A few numbers for the band above Claude's prompt; {} where this repo has no swarm log."""
    if not LOG.exists(): return {}
    entries, nodes = read(), graph(light=True)["nodes"]
    sessions = [n for n in nodes if n["kind"] == "session"]
    roots = [n for n in sessions if not n["parent"]]
    last = min(roots, key=lambda n: n["last_seen"] if n["last_seen"] is not None else 1e12, default=None)  # the newest batch
    batch = [n for n in sessions if last and (n["id"] == last["id"] or n["parent"] == last["id"])]
    ids, feats = {n["id"] for n in batch}, {n["feature"] for n in batch}
    closed = {e["feature"] for e in entries + read_archive() if e.get("metrics", {}).get("closed")}
    if feats and feats <= closed: return {}  # the newest batch is closed: nothing to watch until the next one
    mine = [e for e in entries if e["feature"] in feats]  # notes of older batches stay out of the band
    return {"project": PROJECT, "batch": last["name"] if last else "", "sessions": len(batch),
            "working": sum(n["working"] for n in nodes if n["id"] in ids or n["parent"] in ids),
            "waiting": sum(n["state"] == "waiting" for n in batch),
            "needs_user": sum(e["status"] == "needs_user" for e in mine),
            "open": sum(e["status"] in ("open", "blocked") for e in mine),
            "conflicts": len(radar()["overlaps"]),
            "cost": round(sum(float(n["cost"] or 0) for n in batch), 2),
            "done": sum(n["done"] for n in batch), "total": sum(n["total"] for n in batch)}


def main(argv=None):
    p = argparse.ArgumentParser(description="Swarm log")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add")
    a.add_argument("--feature", required=True); a.add_argument("--type", required=True, choices=TYPES)
    a.add_argument("--status", default="open", choices=STATUSES); a.add_argument("--agent", default="")
    a.add_argument("--ref", default=""); a.add_argument("-m", "--metric", action="append", default=[], help="key=value")
    a.add_argument("text")
    u = sub.add_parser("update"); u.add_argument("id"); u.add_argument("--status", default="", choices=STATUSES + [""])
    u.add_argument("--note", default=""); u.add_argument("--agent", default="")
    l = sub.add_parser("list")
    for k in ("status", "feature", "type"): l.add_argument("--" + k, default="")
    l.add_argument("--new", metavar="READER", default="", help="only what changed since READER's last --new read")
    l.add_argument("--brief", action="store_true", help="one short line per entry, no notes")
    l.add_argument("--archived", action="store_true", help="the archived entries instead of the live log")
    se = sub.add_parser("session").add_subparsers(dest="scmd", required=True)
    sa = se.add_parser("add")
    sa.add_argument("--name", required=True); sa.add_argument("--feature", required=True)
    for k in ("parent", "title", "plan", "id", "cwd"): sa.add_argument("--" + k, default="")
    se.add_parser("list")
    sub.add_parser("install-hooks")
    sub.add_parser("summary")
    c = sub.add_parser("close", help="close features when their batch is merged: full bar, leftovers resolved")
    c.add_argument("features", nargs="+"); c.add_argument("--text", default="Closed with the batch."); c.add_argument("--agent", default="")
    sub.add_parser("archive", help="move closed features into archive/<date>.jsonl.gz")
    ch = sub.add_parser("chat", help="conflict threads between sessions").add_subparsers(dest="ccmd", required=True)
    cs = ch.add_parser("say"); cs.add_argument("thread"); cs.add_argument("--critical", action="store_true"); cs.add_argument("text")
    ca = ch.add_parser("agree"); ca.add_argument("thread"); ca.add_argument("text")
    cl = ch.add_parser("list"); cl.add_argument("thread", nargs="?", default="")
    s = sub.add_parser("serve"); s.add_argument("--port", type=int, default=8765)
    args = p.parse_args(argv)

    if args.cmd == "add":
        metrics = {}
        for kv in args.metric:
            k, _, v = kv.partition("=")
            try: metrics[k] = float(v) if "." in v else int(v)
            except ValueError: metrics[k] = v
        print(append(new_entry(args.feature, args.type, args.status, args.text, args.agent, args.ref, metrics))["id"])
        if args.status == "needs_user": notify(f"{args.feature}: {args.text}")
    elif args.cmd == "update":
        append({"op": "update", "id": args.id, "status": args.status, "note": args.note, "agent": args.agent})
        if args.status == "needs_user": notify(f"#{args.id}: {args.note or 'needs you'}")
    elif args.cmd == "archive":
        n, out = archive()
        print(f"archived {n} entries to {out}" if n else "nothing closed to archive")
    elif args.cmd == "close":
        for f in args.features: print(close(f, args.text, args.agent)["id"])
    elif args.cmd == "list":
        cursors_file = LOG.parent / "cursors.json"
        try: cursors = json.loads(cursors_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError): cursors = {}
        since = cursors.get(args.new, 0) if args.new else 0  # log lines already seen (the file is append-only)
        if not isinstance(since, int): since = 0
        lines = LOG.read_text(encoding="utf-8").splitlines() if LOG.exists() else []
        shown, entries = 0, read_archive() if args.archived else fold(lines)  # the cursor counts exactly the lines read here
        for e in entries:
            if e["seq"] < since: continue
            if all(not getattr(args, k) or e[k] == getattr(args, k) for k in ("status", "feature", "type")):
                shown += 1
                if args.brief:  # the last note too: that is where the user's answer is
                    last = f"  ← {e['notes'][-1]['agent']}: {e['notes'][-1]['text'][:160]}" if e["notes"] else ""
                    print(f"{e['id']} [{e['feature']}/{e['status']}] {e['text'][:100]}{last}")
                else:
                    notes = "".join(f"\n    · {n['agent']}: {n['text']}" for n in e["notes"])
                    print(f"{e['id']} {e['ts'][5:16]} [{e['feature']}/{e['type']}/{e['status']}] {e['agent']}: {e['text']}{notes}")
        if args.new:
            cursors[args.new] = len(lines)
            cursors_file.write_text(json.dumps(cursors), encoding="utf-8")
            if not shown: print("(nothing new)")
    elif args.cmd == "session" and args.scmd == "add":
        rec = {k: getattr(args, k) for k in ("id", "name", "title", "feature", "parent", "plan", "cwd") if getattr(args, k)}
        if rec.get("cwd"): rec["cwd"] = str(Path(rec["cwd"]).expanduser().resolve())
        register(rec); print(rec["name"])
    elif args.cmd == "session":
        for s in load_config().get("sessions", []):
            print(f"{s['name']:<16} {s.get('feature', ''):<8} parent={s.get('parent', '-')[:12]:<12} {s.get('id') or s.get('cwd')}")
    elif args.cmd == "install-hooks":
        settings = Path.home() / ".claude" / "settings.json"
        cfg = json.loads(settings.read_text(encoding="utf-8")) if settings.exists() else {}
        if settings.exists(): settings.with_suffix(".json.bak").write_text(settings.read_text(encoding="utf-8"), encoding="utf-8")
        cmd, added = f"python3 -I {HERE / 'hook.py'}", []
        for ev in ["Notification", "Stop", "StopFailure", "SessionEnd", "SubagentStart", "SubagentStop", "PreToolUse"]:
            groups = cfg.setdefault("hooks", {}).setdefault(ev, [])
            if not any("hook.py" in h.get("command", "") and "swarm-log" in h.get("command", "") or h.get("command") == cmd
                       for g in groups for h in g.get("hooks", [])):
                groups.append({"hooks": [{"type": "command", "command": cmd, "timeout": 10 if ev == "PreToolUse" else 5}]}); added.append(ev)
        settings.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
        print("added: " + (", ".join(added) or "nothing, already there"))
    elif args.cmd == "chat" and args.ccmd == "list":
        for t in chat_threads().values():
            if args.thread and t["id"] != args.thread: continue
            print(f"{t['id']} [{t['status']}] {' · '.join(m['name'] for m in t['members'])}: {', '.join(t['files'])}")
            if args.thread: print("\n".join(_line(m) for m in t["messages"]))
    elif args.cmd == "chat":  # a session writes from its own worktree, which is how the thread knows who it is
        top = toplevel(Path.cwd())
        if not top: sys.exit("run it from your worktree")
        kind = "agree" if args.ccmd == "agree" else "critical" if args.critical else "say"
        chat_post(args.thread, kind, args.text, member_name(top), top)
        print(f"{args.thread}: {chat_threads()[args.thread]['status']}")
    elif args.cmd == "summary":
        print(json.dumps(summary()))
    elif args.cmd == "serve":
        global START_ENV
        START_ENV = PROJECT
        print(f"http://127.0.0.1:{args.port}  ({LOG})", flush=True)
        ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()  # localhost only


if __name__ == "__main__":
    sys.exit(main())
