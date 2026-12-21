---
name: swarm-log
description: Live log and agent graph for Claude sessions on one repo, in a swarm (several sessions in parallel with an orchestrator) or not (a standalone session, or a few started by hand). Use when starting, running or closing a swarm batch; when a session should show up on the page or log decisions and questions for the user even without a swarm; when the user says "swarm", "batch", "lote", "swarm log", "log control", "agent graph", "grafo de agentes", "registra esta sesión", or asks to see or note what the parallel sessions are doing.
---

# log control: the swarm log

A local page (`http://127.0.0.1:8765`) with six views:
- **Notes:** milestones, decisions, problems and questions from each agent. The user comments, changes statuses and
  requests changes there.
- **Agents:** the graph of one orchestrator (picked at the top) with its sessions and subagents. Orange means waiting
  for permission or an answer; "stopped: rate_limit" means cut by the usage limit (the hooks report it).
- **Radar:** files two branches changed at the same time (worktrees against `origin/main`, uncommitted changes
  included), to see a conflict before the merge.
- **Chat:** conflict threads. When a session is about to edit a file another branch is changing, a hook opens a thread
  between the two; they talk it over and the user mediates if they cannot agree.
- **Batch:** a timeline of each session (stretches of activity) and a table of cost, time and tokens per batch.
- **Ponytail:** the cost board, if ponytail is installed.

It costs no tokens: it is a local server reading files. When something moves to `needs_user`, it sends a macOS
notification.

Tool: `python3 ~/.claude/skills/swarm-log/app/log.py` (`LOG` below). Data lives outside the repo, in
`~/<repo>-swarm/` (`log.jsonl` and `swarm.json`), picked from the repo of the current folder; worktrees share the one
of the main checkout. `SWARM_DIR` overrides it. The page opens on that environment and has an **Environment** picker
with every repo or project folder that has Claude sessions; each shows its registered sessions plus the ones of the
last two days nobody registered.

## The orchestrator

1. **Start the page** (once, in the background), from the repo folder: `LOG serve`.
   If the port is taken, one is already running: do not start another.
2. **Register its own session** when the batch starts, with its id (from the session transcript):
   `LOG session add --name orchestrator-<batch> --feature <batch> --title "Swarm <batch> (orchestrator)" --id <session_id>`
3. **Sessions the orchestrator launches show up on their own** in the graph (the app writes in each transcript who
   launched it). To give them a name, a title and a plan, **register them** when launching them. If their id is unknown,
   as with app sessions, give their folder instead:
   `LOG session add --name <feature> --feature <feature> --parent <orchestrator id> --title "…" --cwd <worktree> [--plan <plan.md>]`.
   The same `--name` replaces the entry; `LOG session list` shows them. With `--plan`, **progress comes from the plan's
   checkboxes** (`- [x] 1. **Task**`): agents do not need to log it.
4. **Read only what is new, briefly:** `LOG list --new <your name> --brief` returns what changed since your last read,
   one line per entry (or "(nothing new)"). That keeps the log out of your context; an entry's detail is on the page.
   What the user asked for: `LOG list --new <your name> --status needs_user`.
5. **Answers from the user** arrive as a note on the entry (agent `usuario`), with the entry resolved. `list --new`
   shows it, and `--brief` prints the last note after `←`.
6. When the batch is merged, **close it**: `LOG close <batch> <feature>... --agent <name> --text "PR #N merged"`.
   It resolves whatever was still open in those features and leaves their bars full on the page, so a merged batch
   neither stays at "4/7" nor keeps asking the user questions. Then `LOG archive` moves the closed features into
   `archive/<date>.jsonl.gz` (compressed, nothing lost): the live log stays short and the page has a "show archived"
   box; `LOG list --archived` reads them.
7. **A "wake it with SendMessage" notice** (`swarm-log · conflict thread <id>: <session> is idle…`): a session in a
   conflict thread stopped with a message waiting. Send it that message with SendMessage, to the session the notice
   names, and nothing more. If it stays silent for 3 min, the thread goes to the user.

## Without a swarm

The same tool works for a standalone session, or a few started by hand. What already works on its own: the hooks
(waiting, stopped, ended) for every session of a repo whose `~/<repo>-swarm/` exists, and the radar.
- **Show it on the page:** register the session with no `--parent`, so it is its own root (a batch of one) in the
  picker, with its subagents under it:
  `LOG session add --name <name> --feature <f> --title "…" --id <session_id> [--plan <plan.md>]`.
  Several sessions on one piece of work: register the first one as root and the others with `--parent <its id>`.
- **Log** with `LOG add` as below; `--feature` is free text (the feature, the task, the branch).
- **Notes:** outside a swarm the log does **not** replace per-session notes; keep both, logging only what the user
  must see or decide.
- **When it ends:** `LOG close <f> --agent <name> --text "…"`, as for a batch.

## Each agent (goes in its brief)

- Milestones, decisions, problems and questions:
  `LOG add --feature <f> --type {decision,problem,question,milestone,test,merge,comment,change_request} --status {open,needs_user,blocked,resolved} --agent <name> [-m tasks_done=3 -m tasks_total=9] "text"`.
  **Log little:** decisions, problems, questions and the wrap-up. Not progress, which comes from the plan's
  checkboxes, nor "starting" or "done", which the hooks report. Every entry is a shell command that costs tokens.
- Close or comment on an entry: `LOG update <id> --status resolved --agent <name> --note "…"`.
- What the user must decide goes with `--status needs_user` and **the agent keeps going**; it stops only if it is
  critical (something irreversible, or something that breaks a shared contract).
- In a swarm, this log **replaces per-session notes**.
- **Conflict thread** (a `swarm-log · conflict thread <id>` message before a tool call): another branch is changing the
  same file. Say in one or two lines what you need from it: `LOG chat say <id> "…"`, run from your worktree. Settle who
  changes what, then each side runs `LOG chat agree <id> "summary"`. Use `--critical` only if it is irreversible or breaks a
  shared contract and you cannot agree; the user then mediates. Keep working on what is not in dispute and do not wait for
  replies: they reach you before your next tool call (or, if you are idle, as a message from the orchestrator telling
  you to run `LOG chat list <id>`, which shows the whole thread).

## Hooks

`LOG install-hooks` adds `app/hook.py` to `~/.claude/settings.json` (keeping a `.bak` copy) for Notification, Stop,
StopFailure, SessionEnd, SubagentStart, SubagentStop and PreToolUse. It writes to `~/<repo>-swarm/` only if that
folder exists (repos that use the swarm log), never blocks and always exits 0. PreToolUse opens conflict threads
(`chat.jsonl`) and delivers their new messages; with nothing to say it prints nothing. Only sessions started after it is
installed are seen. It takes about 0.2 s per event.

## Check

`python3 ~/.claude/skills/swarm-log/app/test_log.py` (offline, without touching the data).
