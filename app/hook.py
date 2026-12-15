#!/usr/bin/env python3
"""Claude Code hook: notes session lifecycle events in ~/<repo>-swarm/events.jsonl, only for repos that use the swarm log.

Registered in ~/.claude/settings.json for Notification, Stop, StopFailure, SessionEnd, SubagentStart and SubagentStop.
It never blocks Claude: any error is swallowed and it always exits 0 with no output.
"""
import json, sys, time
from pathlib import Path

try:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import log
    ev = json.load(sys.stdin)
    d = log.data_dir(ev.get("cwd") or None)
    if d.is_dir():  # only repos where a swarm was started
        msg = ev.get("message") or ev.get("error") or ev.get("agent_type") or ev.get("reason") or ""
        log.append({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "sid": ev.get("session_id", ""),
                    "event": ev.get("hook_event_name", ""), "msg": str(msg)[:200]}, d / "events.jsonl")
except Exception:
    pass
sys.exit(0)
