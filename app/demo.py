#!/usr/bin/env python3
"""A made-up swarm to try log control without a real one: an orchestrator, three feature sessions, subagents,
notes, a session waiting for permission and two branches that touch the same file.

  python3 app/demo.py /tmp/lc-demo     # builds it and prints the command that serves it
"""
import json, os, subprocess, sys, time
from pathlib import Path

root = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/lc-demo").expanduser().resolve()
data, projects, repo = root / "demo-swarm", root / "projects", root / "demo"
for d in (data, projects): d.mkdir(parents=True, exist_ok=True)
for f in ("log.jsonl", "events.jsonl", "swarm.json", "cursors.json", "chat.jsonl", "chat-cursors.json"):
    (data / f).unlink(missing_ok=True)

now = time.time()
iso = lambda t: time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(t))
utc = lambda t: time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(t))


def transcript(folder: Path, name: str, stretches, actions, mtime):
    """A transcript with lines every few minutes inside each stretch (hours before now)."""
    folder.mkdir(parents=True, exist_ok=True)
    lines, k = [], 0
    for a, b in stretches:
        t = now - a * 3600
        while t < now - b * 3600:
            tool = actions[k % len(actions)]; k += 1
            lines.append({"type": "assistant", "timestamp": utc(t), "message": {"role": "assistant", "content": [
                {"type": "tool_use", "name": "Bash", "input": {"description": tool}}]}})
            t += 240
    p = folder / f"{name}.jsonl"
    p.write_text("".join(json.dumps(l) + "\n" for l in lines))
    os.utime(p, (mtime, mtime))
    return p


# the repo with two feature worktrees that both touch economy.py
if not repo.exists():
    g = lambda *a, cwd=repo: subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)
    repo.mkdir(); g("init", "-q", "-b", "main")
    (repo / "economy.py").write_text("STOCK_CAP = 500\n"); (repo / "README.md").write_text("demo\n")
    g("add", "."); g("-c", "user.name=demo", "-c", "user.email=demo@example.com", "commit", "-qm", "Start")
    for b, f in (("feat/granaries", "granary.py"), ("feat/character", "character.py")):
        wt = root / b.split("/")[1]; g("worktree", "add", "-q", "-b", b, str(wt))
        (wt / f).write_text("# new\n"); (wt / "economy.py").write_text(f"STOCK_CAP = 500  # touched by {b}\n")
        g("add", ".", cwd=wt); g("-c", "user.name=demo", "-c", "user.email=demo@example.com", "commit", "-qm", f"Work on {b}", cwd=wt)

proj = projects / "-demo"
orch = "0rc4e57r-0000-4000-8000-000000000001"
sessions = [("granaries", "f3", "F3 · Granaries with levels", [(9, 6.5), (5, 3), (1.5, 0.6)], now - 30),
            ("character", "f1d", "F1d · Character", [(8.5, 5), (4, 2.2), (1.2, 0.1)], now - 3600),
            ("voxel", "f4", "F4 · Voxel buildings", [(9.5, 8), (6, 4.5), (2, 0.9)], now - 1800)]
cfg = {"sessions": [{"id": orch, "name": "orchestrator", "title": "Batch 2 (orchestrator)", "feature": "batch2",
                     "steps": ["Design", "Contracts", "Parallel work", "Merge", "Validation", "Game test", "PR"]}]}
transcript(proj, orch, [(10, 9), (6.5, 6), (3, 2), (0.6, 0.05)], ["Merge feature branches", "Run affected tests"], now - 20)
plans = root / "plans"; plans.mkdir(exist_ok=True)
for i, (name, feat, title, stretches, mtime) in enumerate(sessions):
    sid = f"5e55{i:04d}-0000-4000-8000-00000000000{i}"
    transcript(proj, sid, stretches, [f"Implement {feat} task", "dotnet build", "Edit plan checkbox"], mtime)
    plan = plans / f"{feat}.md"
    plan.write_text("Tareas:\n" + "".join(f"- [{'x' if k < 3 + i else ' '}] {k + 1}. **Task {k + 1}** — demo\n" for k in range(7)))
    cfg["sessions"].append({"id": sid, "name": name, "feature": feat, "title": title, "parent": orch, "plan": str(plan)})
    sub = proj / sid / "subagents"; sub.mkdir(parents=True, exist_ok=True)
    for j, kind in enumerate(["implementer", "test-runner"][: 1 + (i != 1)]):
        aid = f"a{i}{j}demo"
        (sub / f"agent-{aid}.meta.json").write_text(json.dumps({"agentType": kind, "description": f"{kind} for {feat}",
                                                                "model": "claude-sonnet-5-5", "finished": j == 1}))
        transcript(sub, f"agent-{aid}", [(stretches[-1][0], stretches[-1][0] - 0.4)], ["Run tests"], now - 4000)
(data / "swarm.json").write_text(json.dumps(cfg, indent=1))

# notes and one session waiting for permission
notes = [("f3", "decision", "resolved", "granaries", "A full warehouse does not buy: overflow only from rent and the commons."),
         ("f1d", "question", "needs_user", "character", "Thefts start at 25 villagers or at 50? Going on with 25 meanwhile."),
         ("f4", "problem", "open", "voxel", "Upgraded granary keeps its old body until reload."),
         ("batch2", "merge", "resolved", "orchestrator", "Merged f3 → f1d → f4 into swarm/batch2, no text conflicts."),
         ("batch2", "test", "open", "orchestrator", "Affected tests: 412 pass, 3 fail (sent back to f4).")]
with open(data / "log.jsonl", "w") as f:
    for k, (feat, typ, st, agent, text) in enumerate(notes):
        f.write(json.dumps({"op": "add", "id": f"d{k}m0", "feature": feat, "type": typ, "status": st, "agent": agent, "ref": "",
                            "text": text, "metrics": {"tests_fail": 3, "tests_pass": 412} if typ == "test" else {},
                            "ts": iso(now - (len(notes) - k) * 1500)}) + "\n")
(data / "events.jsonl").write_text(json.dumps({"ts": iso(now - 60), "sid": "5e550001-0000-4000-8000-000000000001",
                                               "event": "Notification", "msg": "Claude needs your permission to use Bash"}) + "\n")

# a conflict thread on economy.py that the agents could not settle, waiting for the user
app = Path(__file__).resolve().parent
sys.path.insert(0, str(app)); import log
log.LOG, log.notify, log._wake_others = data / "log.jsonl", lambda text: None, lambda *a: None  # no live sessions here
g_dir, c_dir = (os.path.realpath(root / n) for n in ("granaries", "character"))
log.chat_post("e7c0", "open", "", "character", c_dir, file="economy.py",
              members=[{"dir": c_dir, "name": "character"}, {"dir": g_dir, "name": "granaries"}])
for who, d, kind, text in [("character", c_dir, "say", "I need STOCK_CAP per villager (25 each) for thefts. Can I turn the constant into a function?"),
                           ("granaries", g_dir, "say", "Granary levels raise STOCK_CAP by 250 per level. A per-villager cap breaks my upgrade math."),
                           ("character", c_dir, "say", "Then both: cap = 500 + 250 * level, thefts read 25 per villager on top?"),
                           ("granaries", g_dir, "critical", "That changes the save format (the cap is stored). Breaks the economy contract: the user decides.")]:
    log.chat_post("e7c0", kind, text, who, d)
print(f"cd {repo} && SWARM_DIR={data} SWARM_PROJECTS={projects} python3 {app / 'log.py'} serve --port 8766")
