"""Self-check of the swarm log: python3 ~/.claude/skills/swarm-log/app/test_log.py"""
import json, subprocess, tempfile, unittest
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
