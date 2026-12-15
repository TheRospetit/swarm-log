"""Self-check of the swarm log: python3 ~/.claude/skills/swarm-log/app/test_log.py"""
import json, tempfile, unittest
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


if __name__ == "__main__":
    unittest.main()
