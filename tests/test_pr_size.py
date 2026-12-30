import os
import subprocess  # nosec B404: runs git and this repo's script
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pr_size  # noqa: E402


class ParseNumstat(unittest.TestCase):
    def test_edits_binaries_and_renames(self):
        out = "3\t2\ta b.py\0-\t-\tlogo.png\0" + "1\t0\t\0old.py\0new.py\0"
        self.assertEqual(pr_size.parse_numstat(out), {"a b.py": 5, "logo.png": 0, "new.py": 1})

    def test_nothing_changed(self):
        self.assertEqual(pr_size.parse_numstat(""), {})


class Check(unittest.TestCase):
    """Runs the script the way the workflow does, on a real repository."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        # No user or system git config: signing or hooks would break commits.
        self.env = {
            **os.environ,
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_SYSTEM": os.devnull,
            **{
                f"GIT_{who}_{k}": v
                for who in ("AUTHOR", "COMMITTER")
                for k, v in (("NAME", "t"), ("EMAIL", "t@example.com"))
            },
        }
        self.git("init", "-q")
        self.commit({"app.py": 1, ".gitattributes": "gen/* linguist-generated=true\n"})

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.repo, env=self.env, check=True, capture_output=True)  # nosec B603, B607: no shell

    def commit(self, files):
        for name, content in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content if isinstance(content, str) else "x\n" * content)
        self.git("add", "-A")
        self.git("commit", "-qm", "c")

    def check(self, *args, limit=10):
        return subprocess.run(  # nosec B603: no shell, fixed script
            [
                sys.executable,
                str(ROOT / "pr_size.py"),
                "--base",
                "HEAD^1",
                "--head",
                "HEAD",
                "--limit",
                str(limit),
                *args,
            ],
            cwd=self.repo,
            env=self.env,
            capture_output=True,
            text=True,
        )

    def test_at_the_limit_passes_and_one_more_fails(self):
        self.commit({"new.py": 10})
        r = self.check()
        self.assertEqual((r.returncode, r.stdout), (0, "10 changed lines, limit 10.\n"))
        r = self.check(limit=9)
        self.assertEqual(r.returncode, 1)
        self.assertIn("::error title=Pull request too big::10 changed lines, limit 9", r.stdout)
        self.assertIn("'new.py'", r.stdout)

    def test_warn_reports_without_failing(self):
        self.commit({"new.py": 11})
        r = self.check("--warn")
        self.assertEqual(r.returncode, 0)
        self.assertIn("::warning ", r.stdout)

    def test_lockfiles_and_generated_files_do_not_count(self):
        self.commit({"web/bun.lock": 500, "gen/api.py": 500, "new.py": 4})
        self.assertEqual(self.check().stdout, "4 changed lines, limit 10.\n")

    def test_a_pull_request_cannot_mark_its_own_files_generated(self):
        for attributes in ("* linguist-generated=true\n", "*.py -diff\n"):
            with self.subTest(attributes):
                self.commit({"new.py": 500, ".gitattributes": attributes})
                r = self.check()
                self.assertEqual(r.returncode, 1)
                self.assertIn("::error title=Pull request too big::", r.stdout)
                self.git("reset", "-q", "--hard", "HEAD^")

    def test_any_file_name_counts(self):
        # macOS can't create a name that isn't UTF-8, so parse that one alone.
        self.commit({"x\nfile.py": 4, "x\rfile.py": 5})
        self.assertEqual(self.check().stdout, "9 changed lines, limit 10.\n")
        self.assertEqual(pr_size.parse_numstat(os.fsdecode(b"1\t0\t\xff.py\0")), {"\udcff.py": 1})

    def test_a_moved_file_is_not_a_rewrite(self):
        self.commit({"big.py": 500})
        (self.repo / "big.py").rename(self.repo / "moved.py")
        self.commit({})
        self.assertEqual(self.check().returncode, 0)

    def test_a_path_cannot_forge_a_workflow_command(self):
        self.commit({"a\n::set-output name=x::y": 20})
        r = self.check()
        self.assertEqual(r.returncode, 1)
        self.assertEqual([line for line in r.stdout.splitlines() if line.startswith("::set")], [])


if __name__ == "__main__":
    unittest.main()
