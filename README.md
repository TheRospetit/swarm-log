<p align="center">
  <img src="app/logo.svg" width="120" alt="log control">
</p>

<h1 align="center">log control</h1>

<p align="center">
  <em>Several Claude sessions, one repo, one page that tells you what each one is doing.</em>
</p>

<p align="center">
  <img src="https://img.shields.io/github/stars/TheRospetit/swarm-log?style=flat-square&color=111111&label=stars" alt="Stars">
  <img src="https://img.shields.io/badge/Claude%20Code-skill-111111?style=flat-square" alt="Claude Code skill">
  <img src="https://img.shields.io/badge/python-3.9%2B%20%C2%B7%20no%20deps-111111?style=flat-square" alt="Python 3.9+, no dependencies">
  <img src="https://img.shields.io/badge/tokens-0-111111?style=flat-square" alt="Costs no tokens">
  <img src="https://img.shields.io/badge/license-MIT-111111?style=flat-square" alt="MIT license">
</p>

<p align="center">
  <img src="assets/graph.png" width="880" alt="The agent graph: an orchestrator, three feature sessions and their subagents; one session waits for permission and shows in orange with its open question">
</p>

<p align="center">
  <strong>A live log and agent graph for a Claude Code swarm.</strong><br>
  An orchestrator launches feature sessions in parallel worktrees; each one notes its decisions, problems and questions;<br>
  you watch it all from one local page, answer what waits for you, and see merge conflicts before the merge.<br>
  <sub>A local Python server reading local files: it never calls a model, so watching costs no tokens.</sub>
</p>

---

## Why

Running several Claude sessions at once is fast until it isn't. In the batch this was built for, three features were
done in two days, but:

- two sessions sat **stopped at the usage limit** and nobody noticed for hours,
- the merge surfaced **20 failures** from files two branches had both changed,
- and the orchestrator kept re-reading the whole log, **filling its context**.

log control is the page that would have caught all three.

## What you see

| | |
|---|---|
| **Notes** | Every decision, problem, question and milestone the agents logged, by feature and status. Comment, close or ask for changes right on the page. |
| **Agents** | One graph per orchestrator: its sessions and their subagents. Live ones pulse; **orange** means waiting for your permission or answer; `stopped: rate_limit` means cut by the limit. Click a node for its plan, progress and open questions. |
| **Radar** | Files that two worktree branches changed at the same time, committed or not. The conflict, before the merge. |
| **Batch** | A timeline of when each session was actually working, and cost, agent time and tokens per batch, side by side. |
| **Ponytail** | The cost board of [ponytail](https://github.com/DietrichGebert/ponytail), if you use it. |

<p align="center">
  <img src="assets/batch.png" width="49%" alt="Timeline of each session's activity and the cost table per batch">
  <img src="assets/radar.png" width="49%" alt="The radar: economy.py touched by two branches">
</p>

## Cheap on purpose

- **Zero tokens to watch.** The page polls a local server every 5 s; each refresh is ~8 ms of CPU. Closed page, idle server.
- **Few tokens to log.** Progress comes from the ticks in each feature's plan (`- [x] 1. **Task**`), start and stop come from
  hooks, so agents only log what a human needs: decisions, problems, questions.
- **Few tokens to read.** `log.py list --new <me> --brief` returns only what changed since your last read, one line each,
  or `(nothing new)`.
- **A macOS notification** when something needs you, so the page can stay closed.

## Install

```bash
git clone https://github.com/TheRospetit/swarm-log ~/.claude/skills/swarm-log
python3 ~/.claude/skills/swarm-log/app/log.py install-hooks   # optional: waiting / stopped states (backs up settings.json)
```

Python 3.9+ and git; nothing else. Claude picks the skill up by itself when you talk about a swarm, a batch or the agent graph.

### The band above the prompt (optional)

`band/` is a Claude Code mod, `log-control`: a row above the message box with the open batch, sessions working or waiting, notes that need you, conflicts, tasks done and cost, plus a **Log** button that opens the page (and starts the server if it is down). With no open batch it shows only the button. It reads `log.py summary` from the skill above, so install the skill first.

At the prompt of a terminal session:

```
/plugin install log-control --marketplace TheRospetit/swarm-log
```

From a shell:

```bash
claude plugin install log-control --marketplace TheRospetit/swarm-log
```

In the desktop app, where `/plugin` does not run: click + next to the prompt box, then Plugins, Add marketplace with `TheRospetit/swarm-log`, then Add plugin.

## Try it without a swarm

```bash
python3 ~/.claude/skills/swarm-log/app/demo.py /tmp/lc-demo   # prints the command that serves the demo
```

A made-up batch: an orchestrator, three feature sessions, subagents, one session waiting for permission and two branches
fighting over `economy.py`. The screenshots above are that demo.

## Use it

From the repo the swarm works on:

```bash
LOG="python3 ~/.claude/skills/swarm-log/app/log.py"
$LOG serve                                                   # http://127.0.0.1:8765
$LOG session add --name orchestrator --feature batch2 --title "Batch 2" --id <session id>
$LOG session add --name granaries --feature f3 --parent <orchestrator id> --cwd ../repo-worktrees/f3 --plan ../repo-worktrees/f3/notes/plans/f3.md
$LOG add --feature f3 --type question --status needs_user --agent granaries "Does a full warehouse still buy?"
$LOG list --new orchestrator --brief
```

- Data lives **outside the repo**, in `~/<repo>-swarm/` (`log.jsonl`, `swarm.json`, `events.jsonl`); worktrees share it.
- Sessions an orchestrator launches from the Claude app show up in its graph **on their own**; registering them only adds
  a name, a title and a plan.
- The log is append-only JSONL, safe for many agents writing at once.

[`SKILL.md`](SKILL.md) is what Claude reads: the orchestrator's steps and the rules each agent gets in its brief.

## Hooks

`install-hooks` adds `app/hook.py` to `~/.claude/settings.json` for `Notification`, `Stop`, `StopFailure`, `SessionEnd`,
`SubagentStart` and `SubagentStop`. It writes only in repos that use log control, never blocks Claude, always exits 0, and
takes ~0.2 s per event. Sessions started after installing it are the ones it sees.

## Notes

- `python3 app/test_log.py` runs the self-checks, offline, without touching your data.

## Credits

Made by [@TheRospetit](https://github.com/TheRospetit) while building a village sim with a swarm of Claude sessions.
Cost, agent time and tokens per session come from [ponytail](https://github.com/DietrichGebert/ponytail) by
[@DietrichGebert](https://github.com/DietrichGebert): install it to fill the cost columns and the Ponytail tab.

## License

MIT
