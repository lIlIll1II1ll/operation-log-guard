"""End-to-end checks using only temporary, fabricated project data."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


SKILLS = Path(__file__).resolve().parents[1] / "skills"
GUARD = SKILLS / "operation-log-guard/scripts"
WRITER = GUARD / "append_issue_log.py"
SNAPSHOT = GUARD / "snapshot.py"
RECALL = SKILLS / "ops-knowledge-rag/scripts/recall.py"


class ProjectTest(unittest.TestCase):
    def setUp(self):
        parent = tempfile.TemporaryDirectory()
        self.addCleanup(parent.cleanup)
        self.temp = Path(parent.name).resolve()
        self.project = self.temp / "sample"
        self.log = self.project / "docs/operations.md"
        self.log.parent.mkdir(parents=True)
        self.env = {
            "PATH": os.defpath, "HOME": str(self.temp), "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull, "LANG": "C.UTF-8",
        }

    def cli(self, script, *args, fail=False):
        proc = subprocess.run(
            [sys.executable, "-IB", script, *args], env=self.env, cwd=self.project,
            capture_output=True, text=True, timeout=15,
        )
        if fail:
            self.assertNotEqual(0, proc.returncode)
            self.assertNotIn("Traceback", proc.stderr)
        else:
            self.assertEqual(0, proc.returncode, proc.stderr)
        return proc

    def record(self, *args, target="stage", log=None, fail=False):
        path = log or self.log
        p = self.cli(WRITER, path, "--repo-root", path.parent.parent, "--title", "刷新并发",
                     "--issue", "CACHE-12", "--target", target, *args, fail=fail)
        if not fail:
            return dict(s.split("=", 1) for s in p.stdout.splitlines())

    def lookup(self, *args):
        return json.loads(self.cli(RECALL, "--root", self.project, "--json", *args).stdout)

    def test_preflight_and_restore(self):
        path = self.project / "cache.txt"
        path.write_text("before")
        receipt = self.record("--state", "planned", "--problem", "延迟", "--analysis", "压测",
                              "--backup-file", path.name, "--new-file", "test.txt")
        self.assertFalse(Path(receipt["BACKUP"]).is_relative_to(self.project))
        path.write_text("after")
        drill = self.temp / "drill"
        args = [receipt["BACKUP"], "--sha256", receipt["SHA256"], "--extract-to", drill]
        result = json.loads(self.cli(SNAPSHOT, *args).stdout)
        self.assertEqual(result["absent"], ["test.txt"])
        self.assertEqual((drill / path.name).read_text(), "before")
        self.assertEqual(path.read_text(), "after")
        self.cli(SNAPSHOT, *args, fail=True)
        self.cli(SNAPSHOT, receipt["BACKUP"], "--sha256", "0" * 64, fail=True)
        (Path(receipt["BACKUP"]) / "files" / path.name).write_text("changed")
        self.cli(SNAPSHOT, receipt["BACKUP"], fail=True)

    def test_no_new_file_for_invalid_change(self):
        self.record("--state", "planned", "--problem", "missing analysis", fail=True)
        self.record("--state", "verified", "--result", "missing evidence", fail=True)
        self.record("--risk", "major", "--state", "planned", "--problem", "slow",
                    "--analysis", "retry", "--new-file", "new", fail=True)
        self.assertFalse(self.log.exists())

    def test_major_change_reuses_verified_snapshot(self):
        args = ["--risk", "major", "--state", "planned", "--problem", "slow",
                "--analysis", "retry", "--approval", "example approval"]
        receipt = self.record(*args, "--new-file", "new")
        self.record(*args, "--rollback", receipt["BACKUP"], "--rollback-sha256", receipt["SHA256"])
        self.record(*args, "--rollback", receipt["BACKUP"], "--rollback-sha256", "1" * 64, fail=True)
        self.assertEqual(self.lookup("--stats")["v2_events"], 2)

    def test_boundaries(self):
        outside = self.temp / "other"
        outside.write_text("outside")
        (self.project / "linked").symlink_to(outside)
        for name in ("../other", "linked", ".env", ".git/config", "private.pem"):
            self.record("--problem", "timeout", "--backup-file", name, fail=True)
        self.cli(WRITER, self.temp / "outside.md", "--repo-root", self.project, "--problem", "x", fail=True)
        self.assertFalse(self.log.exists())

    def test_sensitive_text(self):
        marker = "made-up-example"
        field = "password=" + marker
        self.record("--problem", field, fail=True)
        self.assertFalse(self.log.exists())
        self.log.write_text("## 缓存\n" + field)
        self.assertNotIn(marker, json.dumps(self.lookup("缓存")))

    @unittest.skipUnless(shutil.which("git", path=os.defpath), "requires Git")
    def test_git_snapshot_scope(self):
        def git(*args):
            subprocess.run(["git", *args], cwd=self.project, env=self.env, check=True,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        git("init", "--quiet", "--template=")
        for name in ("one", "other"):
            (self.project / name).write_text("base\n")
        git("add", "one", "other")
        git("-c", "user.name=Demo", "-c", "user.email=demo@example.invalid",
            "commit", "-qm", "fixture")
        (self.project / "one").write_text("change\n")
        (self.project / "other").write_text("out-of-scope\n")
        receipt = self.record("--problem", "refresh", "--git-backup", "--backup-file", "one")
        folder = Path(receipt["GIT_BACKUP"])
        patch = (folder / "git_diff.patch").read_text()
        self.assertIn("change", patch)
        self.assertNotIn("out-of-scope", patch)
        self.cli(SNAPSHOT, folder, "--sha256", receipt["SHA256"])

    def test_old_review_link_and_preservation(self):
        old = "## 缓存修复前\n\n旧记录保留\n\n" + chr(96) * 3 + "\n## 示例\n" + chr(96) * 3 + "\n"
        self.log.write_text(old)
        review = self.lookup("--inventory", "--review")["records"]
        self.assertEqual(len(review), 1)
        key = review[0]["history_id"]
        self.record("--related", key, "--result", "复核已记录")
        self.assertTrue(self.log.read_text().startswith(old))
        self.assertEqual(self.lookup("--inventory", "--review")["records"], [])
        new, previous = self.lookup("--issue", key)
        self.assertEqual(new["related"], [key])
        self.assertEqual(previous["followups"][0]["issue"], "CACHE-12")
        self.assertEqual(self.lookup("--stats")["legacy_view"]["unique_sections"], 1)

    def test_daily_and_previous_state(self):
        self.record("--layout", "daily", "--state", "failed", "--evidence", "sample", "--result", "timeout")
        self.record("--result", "additional note")
        self.record("--result", "other", target="test")
        self.assertFalse(self.log.exists())
        row, = self.lookup("--issue", "CACHE-12", "--target", "stage")
        self.assertEqual(row["state"], "failed")
        self.assertEqual([e["state"] for e in row["timeline"]], ["failed", "note"])
        self.assertEqual(self.lookup("--issue", "CACHE-12", "--target", "absent"), [])

    def test_chinese_legacy_layout(self):
        old = self.log.with_name("问题处理记录.md")
        old.write_text("## 归档记录\n### 标题\n- 延迟排查\n### 结果\n- 已复测\n")
        row, = self.lookup("延迟排查")
        self.assertEqual(row["format"], "V1格式")
        self.assertEqual(row["category"], "有结果字段")

    def test_project_separation(self):
        second = self.temp / "second/docs/operations.md"
        second.parent.parent.mkdir()
        self.record("--problem", "first")
        self.record("--problem", "second", log=second)
        rows = self.lookup("--root", second.parent.parent, "--issue", "CACHE-12")
        self.assertEqual(len(rows), 2)
        self.assertEqual(len({r["project"] for r in rows}), 2)

    def test_missing_and_external_sources(self):
        (self.temp / "outside.md").write_text("## 外部条目")
        self.log.symlink_to(self.temp / "outside.md")
        response = self.cli(RECALL, "--root", self.project, "--stats", fail=True)
        self.assertEqual(json.loads(response.stdout)["files"], 0)

    def test_explicit_case_invalidation(self):
        text = "只更新一个条目"
        self.log.write_text("## 刷新\n" + text + "\n")
        ref = {"file": self.log.name, "sha256": sha256(text.encode()).hexdigest()}
        case = {"title": "缓存", "issue": "CASE-ONE", "lesson": "核对",
                "limit": "示例", "regression": "重复", "refs": [ref]}
        self.log.with_name("cases.json").write_text(json.dumps([case]))
        self.assertEqual(self.lookup("--stats")["cards"], 0)
        self.assertEqual(self.lookup("--cards", "--stats")["cards"], 1)
        self.log.write_text("## 刷新\n已改动\n")
        stat = self.cli(RECALL, "--root", self.project, "--cards", "--stats", fail=True)
        self.assertEqual(json.loads(stat.stdout)["cards"], 0)

    def test_cooperating_writers(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            ids = list(pool.map(lambda n: self.record("--result", str(n))["EVENT"], range(12)))
        row, = self.lookup("--issue", "CACHE-12")
        self.assertEqual(len(row["timeline"]), 12)
        self.assertEqual(set(ids), {event["entry_id"] for event in row["timeline"]})


if __name__ == "__main__":
    unittest.main()
