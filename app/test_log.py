"""Self-check of the swarm log: python3 ~/.claude/skills/swarm-log/app/test_log.py"""
import json, os, subprocess, sys, tempfile, unittest
from pathlib import Path
import log


class FoldTests(unittest.TestCase):
    def test_add_update_and_bad_lines(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "log.jsonl"
            e = log.append(log.new_entry("f1c", "problem", "open", "falla", "implementer", metrics={"tests_fail": 2}), p)
            log.append({"op": "update", "id": e["id"], "status": "resolved", "note": "arreglado"}, p)
            log.append({"op": "update", "id": "nope", "status": "resolved"}, p)  # unknown id: ignored
            with open(p, "a") as f: f.write('{"op": "add", "id"')  # half-written line: ignored
            [got] = log.read(p)
            self.assertEqual(got["status"], "resolved")
            self.assertEqual(got["notes"][0]["text"], "arreglado")
            self.assertEqual(got["metrics"], {"tests_fail": 2})

    def test_rejects_bad_type_status_and_empty_text(self):
        for args in (("f", "bogus", "open", "x"), ("f", "test", "bogus", "x"), ("f", "test", "open", "  ")):
            with self.assertRaises(ValueError): log.new_entry(*args)


class SessionTests(unittest.TestCase):
    def test_register_replaces_by_name_and_needs_id_or_cwd(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "swarm.json"
            log.register({"id": "pending", "name": "f4", "feature": "f4"}, p)
            log.register({"cwd": "/x/f4", "name": "f4", "feature": "f4", "parent": "orq"}, p)
            [s] = log.load_config(p)["sessions"]
            self.assertEqual(s["cwd"], "/x/f4")
            with self.assertRaises(ValueError): log.register({"name": "f5", "feature": "f5"}, p)

    def test_transcript_by_cwd_is_the_newest_of_its_project(self):
        with tempfile.TemporaryDirectory() as d:
            old, log.PROJECTS = log.PROJECTS, Path(d)
            try:
                folder = Path(d) / "-Users-me-repo-worktrees-f4-voxel"; folder.mkdir()
                a, b = folder / "a.jsonl", folder / "b.jsonl"; a.write_text("{}"); b.write_text("{}")
                import os; os.utime(a, (1, 1))
                self.assertEqual(log.transcript({"name": "f4", "cwd": "/Users/me/repo-worktrees/f4.voxel"}), b)
            finally:
                log.PROJECTS = old


class LiveTests(unittest.TestCase):
    def test_plan_ticks_are_the_progress(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "f.md"
            p.write_text("Tareas:\n- [x] 1. **Datos** — a\n- [ ] 2. **Nodo.** b\n", encoding="utf-8")
            self.assertEqual(log.plan_tasks(str(p)), (["Datos", "Nodo"], 1))
            p.write_text("1. **Datos.** a\n", encoding="utf-8")
            self.assertEqual(log.plan_tasks(str(p)), (["Datos"], None))

    def test_activity_splits_on_gaps_and_reads_incrementally(self):
        with tempfile.TemporaryDirectory() as d:
            t = Path(d) / "s.jsonl"
            line = lambda ts: '{"type":"user","timestamp":"2026-12-15T%s.000Z"}\n' % ts
            t.write_text(line("10:00:00") + line("10:04:00"))
            with open(t, "a") as f: f.write(line("11:00:00") + '{"timestamp":"2026-12-15T11:0')  # half-written tail
            segs = log.activity(t)
            self.assertEqual(len(segs), 2); self.assertEqual(segs[0][1] - segs[0][0], 240)
            with open(t, "a") as f: f.write('2:00.000Z"}\n')
            self.assertEqual(log.activity(t)[1][1] - log.activity(t)[1][0], 120)

    def test_hook_state(self):
        ev = [{"ts": "2026-12-15T10:00:00", "event": "Notification", "msg": "permiso"}]
        t = log.time.mktime(log.time.strptime("2026-12-15T10:00:00", "%Y-%m-%dT%H:%M:%S"))
        self.assertEqual(log.hook_state(ev, t), ("waiting", "permiso"))
        self.assertEqual(log.hook_state(ev, t + 60)[0], "working")
        self.assertEqual(log.hook_state([{"ts": "2026-12-15T10:00:00", "event": "StopFailure", "msg": "rate_limit"}], t), ("stopped", "rate_limit"))


class RadarTests(unittest.TestCase):
    def test_spaces_in_names_are_no_conflict_and_a_shared_file_is(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = f"{tmp}/repo"; Path(d).mkdir()
            git = lambda *a, cwd=d: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=cwd, check=True, capture_output=True)
            git("init", "-q", "-b", "main"); Path(d, "base.txt").write_text("0"); git("add", "."); git("commit", "-qm", "base")
            for name, own in (("a", "x/a b.txt"), ("c", "x/c b.txt")):
                w = f"{tmp}/{name}"; git("worktree", "add", "-q", "-b", name, w)
                Path(w, "x").mkdir(); Path(w, own).write_text(name); Path(w, "shared.txt").write_text(name)
                git("add", ".", cwd=w); git("commit", "-qm", name, cwd=w)
            old, log.REPO = log.REPO, Path(d)
            try: r = log.radar()
            finally: log.REPO = old
            self.assertEqual([o["file"] for o in r["overlaps"]], ["shared.txt"])


class ChatTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); tmp = self.tmp.name
        self.saved = log.REPO, log.LOG, log.notify, log.CLAUDE, log.CONFIG, log.WAKE_WAIT
        self.notes = []; log.notify = self.notes.append
        d = f"{tmp}/repo"; Path(d).mkdir()
        git = lambda *a, cwd=d: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=cwd, check=True, capture_output=True)
        git("init", "-q", "-b", "main"); Path(d, "eco.txt").write_text("0"); Path(d, "b.txt").write_text("0")
        git("add", "."); git("commit", "-qm", "base")
        self.a, self.b = f"{tmp}/wa", f"{tmp}/wb"
        for w in (self.a, self.b): git("worktree", "add", "-q", "-b", Path(w).name, w)
        Path(self.b, "eco.txt").write_text("b"); Path(self.b, "b.txt").write_text("b")  # wb changes both, uncommitted
        log.REPO, log.LOG = Path(d), Path(tmp, "swarm", "log.jsonl")
        self.chat = log.chat_path()
        self.da, self.db = os.path.realpath(self.a), os.path.realpath(self.b)
        log.CLAUDE, log.CONFIG = Path(tmp, "claude"), Path(tmp, "swarm", "swarm.json")
        for name, d in (("a", self.da), ("b", self.db)): self.session(name, d, "busy")

    def session(self, name, d, status):
        """A live session in Claude Code's registry (this test's own pid, so it counts as running)."""
        (log.CLAUDE / "sessions").mkdir(parents=True, exist_ok=True)
        (log.CLAUDE / "sessions" / f"{name}.json").write_text(json.dumps(
            {"pid": os.getpid(), "sessionId": f"sid-{name}", "cwd": d, "status": status, "startedAt": 1,
             "hostSessionId": f"local_{name}"}) + "\0\0")

    def orchestrator(self, status):
        log.register({"id": "sid-o", "name": "orq", "feature": "batch"}, log.CONFIG)
        log.register({"cwd": self.db, "name": "wb", "feature": "f", "parent": "sid-o"}, log.CONFIG)
        self.session("o", self.tmp.name, status)

    def tearDown(self):
        log.REPO, log.LOG, log.notify, log.CLAUDE, log.CONFIG, log.WAKE_WAIT = self.saved; self.tmp.cleanup()

    def test_detection_opens_one_thread_per_pair_and_adds_files(self):
        self.assertEqual(log.chat_conflict("own.txt", self.a), [])  # nobody else touches it: no thread, no words
        [(tid, rel)] = log.chat_conflict(f"{self.a}/eco.txt", self.a)
        self.assertEqual(rel, "eco.txt")  # relative to the repo, as the thread shows it
        self.assertEqual(log.chat_conflict("eco.txt", self.a), [])  # same file again: already known
        self.assertEqual(log.chat_conflict("b.txt", self.a), [(tid, "b.txt")])  # another file: same thread
        [t] = log.chat_threads().values()
        self.assertEqual((t["files"], {m["name"] for m in t["members"]}), (["eco.txt", "b.txt"], {"wa", "wb"}))

    def test_delivery_is_once_others_only_and_skips_closed_threads_for_new_sessions(self):
        [(tid, _)] = log.chat_conflict("eco.txt", self.a)
        log.chat_post(tid, "say", "I keep the cap", "wa", self.da)
        box = log.chat_inbox("sid-b", self.db)
        self.assertIn("wa opened it on eco.txt", box); self.assertIn("I keep the cap", box); self.assertIn("chat say", box)
        self.assertEqual(log.chat_inbox("sid-b", self.db), "")  # nothing new
        self.assertEqual(log.chat_inbox("sid-a", self.da), "")  # its own words do not come back
        log.chat_post(tid, "say", "ok", "usuario")
        box = log.chat_inbox("sid-a", self.da)
        self.assertIn("usuario: ok", box); self.assertIn("chat say", box)  # sid-a's first word of this thread: the help
        log.chat_post(tid, "say", "and now?", "wb", self.db)
        box = log.chat_inbox("sid-a", self.da)
        self.assertNotIn(log.CHAT_HELP, box); self.assertIn(f"chat say|agree {tid}", box)  # later: a one-line hint
        log.chat_post(tid, "status", "", "usuario", status="resolved")
        self.assertEqual(log.chat_inbox("sid-new", self.db), "")

    def test_consensus_reopen_and_escalation(self):
        [(tid, _)] = log.chat_conflict("eco.txt", self.a)
        st = lambda: log.chat_threads()[tid]["status"]
        log.chat_post(tid, "agree", "you take it", "wa", self.da); self.assertEqual(st(), "open")
        log.chat_post(tid, "agree", "I take it", "wb", self.db); self.assertEqual(st(), "consensus")
        log.chat_post(tid, "say", "wait, one more thing", "wa", self.da); self.assertEqual(st(), "open")
        for i in range(log.ESCALATE):  # the reopening started a fresh count
            log.chat_post(tid, "say", f"no {i}", "wb" if i % 2 else "wa", self.db if i % 2 else self.da)
        self.assertEqual(st(), "needs_user"); self.assertEqual(len(self.notes), 1)
        log.chat_post(tid, "say", "do it this way", "usuario")
        log.chat_post(tid, "agree", "fine", "wa", self.da); log.chat_post(tid, "agree", "fine", "wb", self.db)
        self.assertEqual(st(), "consensus")
        log.chat_post(tid, "critical", "breaks the save format", "wb", self.db); self.assertEqual(st(), "needs_user")
        with self.assertRaises(ValueError): log.chat_post("nope", "say", "x", "wa", self.da)

    def test_a_busy_orchestrator_is_asked_once_to_wake_an_idle_member(self):
        [(tid, _)] = log.chat_conflict("eco.txt", self.a)
        self.orchestrator("busy"); self.session("b", self.db, "idle")
        log.chat_post(tid, "say", "can I take it?", "wa", self.da)
        log.chat_post(tid, "say", "please answer", "wa", self.da)
        box = log.chat_inbox("sid-o", self.tmp.name)
        self.assertEqual(box.count("Wake it with SendMessage to local_b"), 1)  # once per idle member
        self.assertIn(f"chat list {tid}", box); self.assertNotIn("Reply:", box)
        self.assertEqual(log.chat_inbox("sid-o", self.tmp.name), "")
        self.assertNotIn("orchestrator", log.chat_inbox("sid-b", self.db))  # the members do not see the wake record
        log.chat_post(tid, "say", "here, take it", "wb", self.db)  # it woke up and answered
        log.chat_post(tid, "say", "thanks", "wa", self.da)  # idle again: a new wake is allowed
        self.assertIn("Wake it", log.chat_inbox("sid-o", self.tmp.name))
        self.assertEqual(log.chat_threads()[tid]["status"], "open"); self.assertEqual(self.notes, [])

    def test_no_busy_orchestrator_or_no_session_sends_the_thread_to_the_user(self):
        [(tid, _)] = log.chat_conflict("eco.txt", self.a)
        self.orchestrator("idle"); self.session("b", self.db, "idle")
        log.chat_post(tid, "say", "can I take it?", "wa", self.da)
        self.assertEqual(log.chat_threads()[tid]["status"], "needs_user"); self.assertIn("wb is stopped", self.notes[0])
        log.chat_post(tid, "status", "", "usuario", status="open")
        (log.CLAUDE / "sessions" / "b.json").unlink()  # no session in wb any more
        log.chat_post(tid, "say", "hello?", "wa", self.da)
        self.assertIn("wb is not running", self.notes[1])
        log.chat_post(tid, "say", "I decide: wa takes it", "usuario")  # already with the user: no second call
        self.assertEqual(len(self.notes), 2)

    def test_a_woken_member_that_stays_silent_goes_to_the_user(self):
        [(tid, _)] = log.chat_conflict("eco.txt", self.a)
        self.orchestrator("busy"); self.session("b", self.db, "idle")
        log.chat_post(tid, "say", "can I take it?", "wa", self.da)
        log.chat_overdue(); self.assertEqual(log.chat_threads()[tid]["status"], "open")  # still within the wait
        log.WAKE_WAIT = -1
        log.chat_inbox("sid-a", self.da)  # any delivery checks the wait
        t = log.chat_threads()[tid]
        self.assertEqual(t["status"], "needs_user"); self.assertIn("did not answer", t["messages"][-1]["text"])
        self.assertIn("wb is stopped", self.notes[0])

    def test_hook_tells_only_when_there_is_something(self):
        hook = Path(__file__).with_name("hook.py")
        env = dict(os.environ, SWARM_DIR=str(log.LOG.parent), SWARM_PROJECTS=self.tmp.name, CLAUDE_CONFIG_DIR=str(log.CLAUDE))
        log.LOG.parent.mkdir(parents=True)
        run = lambda tool, path, sid: subprocess.run([sys.executable, str(hook)], capture_output=True, text=True, env=env, input=json.dumps(
            {"hook_event_name": "PreToolUse", "session_id": sid, "cwd": self.a, "tool_name": tool, "tool_input": {"file_path": path}})).stdout
        self.assertEqual(run("Edit", "own.txt", "s1"), "")
        out = json.loads(run("Edit", "eco.txt", "s1"))["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "PreToolUse")
        self.assertTrue(out["additionalContext"].startswith("swarm-log · eco.txt is also being changed by wb"))
        self.assertIn(log.CHAT_HELP, out["additionalContext"])
        self.assertEqual(run("Read", "", "s1"), "")
        self.assertFalse((log.LOG.parent / "events.jsonl").exists())  # tool calls are not logged as events


class SummaryTests(unittest.TestCase):
    def test_newest_batch_and_only_its_notes(self):
        node = lambda i, parent="", seen=0, feature="", **k: {"id": i, "name": i, "kind": k.get("kind", "session"), "parent": parent,
            "feature": feature, "working": k.get("working", False), "state": k.get("state", ""), "last_seen": seen,
            "cost": k.get("cost", ""), "done": 1, "total": 2}
        nodes = [node("old", seen=9000), node("f1", "old", 9000, "f1", cost="5"), node("sub-old", "f1", kind="subagent", working=True),
                 node("new", seen=3), node("f2", "new", 10, "f2", cost="2.5", state="waiting"),
                 node("sub-new", "f2", kind="subagent", working=True)]
        entries = [{"feature": "f1", "status": "needs_user"}, {"feature": "f2", "status": "needs_user"}, {"feature": "f2", "status": "open"}]
        saved = log.LOG, log.graph, log.read, log.radar
        with tempfile.TemporaryDirectory() as d:
            log.LOG = Path(d) / "log.jsonl"
            self.assertEqual(log.summary(), {})  # no log: no band
            log.LOG.write_text("")
            log.graph, log.read = (lambda light=False: {"nodes": nodes}), (lambda: entries)
            log.radar = lambda: {"overlaps": []}
            try: s = log.summary()
            finally: log.LOG, log.graph, log.read, log.radar = saved
        self.assertEqual((s["batch"], s["sessions"], s["working"], s["waiting"], s["needs_user"], s["open"], s["cost"]),
                         ("new", 2, 1, 1, 1, 1, 2.5))


class ServerTests(unittest.TestCase):
    def test_other_sites_cannot_write_or_read(self):
        import http.client, threading
        with tempfile.TemporaryDirectory() as d:
            old, log.LOG = log.LOG, Path(d) / "log.jsonl"
            srv = log.ThreadingHTTPServer(("127.0.0.1", 0), log.Handler); port = srv.server_address[1]
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            def ask(method, host, origin=None):
                c = http.client.HTTPConnection("127.0.0.1", port)
                h = {"Host": host, "Content-Type": "text/plain"} | ({"Origin": origin} if origin else {})
                c.request(method, "/api/add" if method == "POST" else "/api/log", body='{"text": "hi"}' if method == "POST" else None, headers=h)
                return c.getresponse().status
            try:
                me = f"127.0.0.1:{port}"
                self.assertEqual(ask("POST", me, "http://evil.example"), 403)
                self.assertEqual(ask("POST", me), 403)  # no Origin: not the page
                self.assertEqual(ask("GET", f"evil.example:{port}"), 403)  # DNS rebinding
                self.assertEqual(ask("POST", me, f"http://{me}"), 200)
                self.assertEqual(ask("GET", f"localhost:{port}"), 200)
                self.assertEqual(len(log.read()), 1)
            finally:
                srv.shutdown(); srv.server_close(); log.LOG = old


class CloseTests(unittest.TestCase):
    def test_close_resolves_leftovers_and_fills_the_bar(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "log.jsonl"
            q = log.append(log.new_entry("f1", "question", "needs_user", "¿25 o 50?"), p)
            log.append(log.new_entry("f2", "question", "needs_user", "otra"), p)
            log.close("f1", "PR merged", "orq", p)
            by = {e["text"]: e for e in log.read(p)}
            self.assertEqual(by["¿25 o 50?"]["status"], "resolved")
            self.assertEqual(by["otra"]["status"], "needs_user")  # other features untouched
            self.assertEqual(by["PR merged"]["metrics"], {"closed": 1})


class ArchiveTests(unittest.TestCase):
    def test_closed_features_move_to_the_archive_and_the_rest_stays(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "log.jsonl"
            a = log.append(log.new_entry("f1", "decision", "open", "vieja"), p)
            log.append({"op": "update", "id": a["id"], "note": "nota"}, p)
            log.append(log.new_entry("f2", "decision", "open", "viva"), p)
            log.close("f1", "PR merged", "orq", p)
            n, out = log.archive(p)
            self.assertEqual(n, 2)
            self.assertEqual([e["text"] for e in log.read(p)], ["viva"])
            old = {e["text"]: e for e in log.read_archive(p)}
            self.assertEqual(old["vieja"]["notes"][-1]["text"], "closed with the batch")  # updates went along
            self.assertEqual(log.archive(p), (0, None))


if __name__ == "__main__":
    unittest.main()
