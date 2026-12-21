#!/usr/bin/env python3
"""Claude Code hook: notes session lifecycle events in ~/<repo>-swarm/events.jsonl, only for repos that use the swarm log.

Registered in ~/.claude/settings.json for Notification, Stop, StopFailure, SessionEnd, SubagentStart, SubagentStop
and PreToolUse. PreToolUse logs nothing: before an Edit/Write/MultiEdit of a file another worktree also changed it
opens a conflict thread, and before any tool it hands the session the chat messages it has not seen yet; with
nothing new it prints nothing (0 tokens).
It never blocks Claude: any error is swallowed and it always exits 0.
"""
import json, sys, time
from pathlib import Path

try:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import log
    ev = json.load(sys.stdin)
    cwd = ev.get("cwd") or None
    d = log.data_dir(cwd)
    if d.is_dir() and ev.get("hook_event_name") == "PreToolUse":
        log.LOG, log.CONFIG, log.REPO = d / "log.jsonl", d / "swarm.json", log.repo_root(cwd)  # the session's repo, not the hook's
        top, inp, notices = log.toplevel(cwd), ev.get("tool_input") or {}, {}
        if ev.get("tool_name") in ("Edit", "Write", "MultiEdit") and inp.get("file_path"):
            for tid, rel in log.chat_conflict(inp["file_path"], cwd):
                t = log.chat_threads()[tid]
                others = ", ".join(m["name"] for m in t["members"] if m["dir"] != top)
                notices[tid] = f"swarm-log · {rel} is also being changed by {others}: conflict thread {tid} on {', '.join(t['files'])} [{t['status']}]."
        if ev.get("agent_id"):  # a subagent's tool call must not swallow its parent's messages; it starts fresh, so full help
            say = "\n".join(list(notices.values()) + [log.CHAT_HELP]) if notices else ""
        else:
            say = log.chat_inbox(ev.get("session_id", ""), top, notices=notices)
        if say:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": say}}))
    elif d.is_dir():  # only repos where a swarm was started
        msg = ev.get("message") or ev.get("error") or ev.get("agent_type") or ev.get("reason") or ""
        log.append({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "sid": ev.get("session_id", ""),
                    "event": ev.get("hook_event_name", ""), "msg": str(msg)[:200]}, d / "events.jsonl")
except Exception:
    pass
sys.exit(0)
