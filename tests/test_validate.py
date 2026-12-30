"""validate.py: the repo passes, and the safe-git checks catch regressions.

Stdlib only:
    python3 -m unittest discover -s tests
"""

import importlib.util
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

_spec = importlib.util.spec_from_file_location("validate", Path(__file__).parent.parent / "validate.py")
validate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(validate)

SETTINGS = json.loads(validate.CLAUDE_SETTINGS.read_text())


def errors_for(settings: dict) -> list[str]:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "settings.json"
        path.write_text(json.dumps(settings))
        return validate.check_claude_settings(path)


class RepoPasses(unittest.TestCase):
    def test_main_exits_zero(self):
        self.assertEqual(validate.main(), 0)


class SafeGitPolicy(unittest.TestCase):
    def test_shipped_settings_pass(self):
        self.assertEqual(errors_for(SETTINGS), [])

    def test_missing_required_deny_fails(self):
        for rule in validate.REQUIRED_DENY:
            with self.subTest(rule=rule):
                perms = dict(SETTINGS["permissions"], deny=[r for r in SETTINGS["permissions"]["deny"] if r != rule])
                errors = errors_for({"permissions": perms})
                self.assertTrue(any(rule in e for e in errors), errors)

    def test_broad_allow_fails(self):
        for rule in (
            "Bash",
            "Bash(*)",
            "Bash(g*)",
            "Bash(git *)",
            "Bash(git:*)",
            "Bash(gh *)",
            "Bash(git push *)",
            "Bash(git push*)",
            "Bash(git push:*)",
            "Bash(gh api*)",
        ):
            with self.subTest(rule=rule):
                perms = dict(SETTINGS["permissions"], allow=SETTINGS["permissions"]["allow"] + [rule])
                self.assertTrue(errors_for({"permissions": perms}))


class ReadOnlyTools(unittest.TestCase):
    def persona_errors(self, tools: str) -> list[str]:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "wren.md"
            path.write_text(f"---\nname: wren\ntier: 0\ndescription: Reads.\nmodel: haiku\ntools: {tools}\n---\n")
            return validate.check_file(path)

    def test_read_tools_pass(self):
        self.assertEqual(self.persona_errors("Read, Grep, Glob, WebFetch"), [])

    def test_write_and_dispatch_tools_fail(self):
        for tool in ("Edit", "Write", "NotebookEdit", "Agent", "Task", "Bash", "Bash(gitleaks*)"):
            with self.subTest(tool=tool):
                self.assertTrue(self.persona_errors(f"Read, {tool}"))


class UnattendedRuns(unittest.TestCase):
    def settings_errors(self, permissions: dict) -> list[str]:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "unattended.json"
            path.write_text(json.dumps({"permissions": permissions}))
            return validate.check_unattended_settings(path)

    def test_missing_or_false_key_fails(self):
        good = {key: True for key in validate.REQUIRED_UNATTENDED}
        self.assertEqual(self.settings_errors(good), [])
        for key in good:
            for bad in ({k: v for k, v in good.items() if k != key}, dict(good, **{key: False})):
                with self.subTest(key=key, bad=bad):
                    self.assertTrue(any(key in e for e in self.settings_errors(bad)))

    def launch(self, version: str) -> subprocess.CompletedProcess:
        """Run the launcher with a stub claude that reports `version` and echoes its arguments."""
        with tempfile.TemporaryDirectory() as tmp:
            stub = Path(tmp) / "claude"
            stub.write_text(
                "#!/bin/sh\n"
                f'if [ "$1" = --version ]; then echo "{version} (Claude Code)"; exit; fi\n'
                "printf '%s\\n' \"$@\"\n"
            )
            stub.chmod(0o755)
            env = dict(os.environ, PATH=f"{tmp}{os.pathsep}{os.environ['PATH']}")
            return subprocess.run(
                [str(validate.UNATTENDED_LAUNCHER), "--agent", "owl", "-p", "two words"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )

    def test_launcher_refuses_old_versions(self):
        for version in ("2.1.320", "2.1.99", "1.9.999", ""):
            with self.subTest(version=version):
                result = self.launch(version)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")

    def test_launcher_passes_the_settings_and_arguments(self):
        for version in ("2.1.321", "2.1.1000", "2.10.0"):
            with self.subTest(version=version):
                result = self.launch(version)
                self.assertEqual(
                    result.stdout.splitlines(),
                    ["--settings", str(validate.UNATTENDED_SETTINGS), "--agent", "owl", "-p", "two words"],
                )

    def test_scripts_must_use_the_launcher(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "run.sh"
            for line in (
                "claude -p hi",
                "exec claude -p hi",
                'x="$(claude -p hi)"',
                "A=1 claude -p hi",
                "true && claude",
            ):
                with self.subTest(line=line):
                    path.write_text(f"#!/bin/sh\n{line}\n")
                    self.assertTrue(validate.check_script(path))
            path.write_text("# claude\nscripts/claude-unattended.sh -p hi\ncat nest/claude/unattended.json\n")
            self.assertEqual(validate.check_script(path), [])


class DocLinks(unittest.TestCase):
    def check(self, text: str) -> list[str]:
        with tempfile.NamedTemporaryFile("w", suffix=".md", dir=validate.ROOT / "tests", delete=False) as f:
            f.write(text)
        path = Path(f.name)
        try:
            return validate.check_links(path)
        finally:
            path.unlink()

    def test_broken_reference_fails(self):
        self.assertTrue(self.check("see `nest/README.md` and [x](agents/nope.md)"))

    def test_real_reference_passes(self):
        self.assertEqual(self.check("see `nest/claude/settings.json` and [x](../agents/crow.md)"), [])

    def test_placeholders_globs_and_dirs_are_skipped(self):
        self.assertEqual(self.check("`nest/gh-aw/shared/<bird>.md`, `agents/*.md`, `roost/`, `skills/council/`"), [])


class LabelsFile(unittest.TestCase):
    def test_every_declared_label_parses(self):
        spec = importlib.util.spec_from_file_location("sync_labels", validate.ROOT / "sync_labels.py")
        sync_labels = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sync_labels)
        self.assertEqual(sync_labels.main(["--check"]), 0)


class ExtraLabels(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("sync_labels", validate.ROOT / "sync_labels.py")
        self.sync_labels = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.sync_labels)

    def check(self, text: str) -> int:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "extra.yml"
            path.write_text(text)
            return self.sync_labels.main(["--check", str(path)])

    def test_extra_label_is_added(self):
        self.assertEqual(self.check('- name: "my-own"\n  color: "FFFFFF"\n  description: "Mine."\n'), 0)

    def test_redefining_a_rookery_label_fails(self):
        self.assertEqual(self.check('- name: "needs-you"\n  color: "FFFFFF"\n  description: "Mine."\n'), 1)

    def test_malformed_extra_file_fails(self):
        self.assertEqual(self.check('- name: "oops"\n'), 1)

    def test_item_without_name_fails(self):
        good = '- name: "my-own"\n  color: "FFFFFF"\n  description: "Mine."\n'
        self.assertEqual(self.check(good + '- color: "FFFFFF"\n  description: "No name."\n'), 1)

    def test_was_after_description_fails(self):
        text = '- name: "new-label"\n  color: "FFFFFF"\n  description: "Example"\n  was: "old-label"\n'
        self.assertEqual(self.check(text), 1)

    def test_unknown_field_fails(self):
        text = '- name: "new-label"\n  color: "FFFFFF"\n  description: "Example"\n  extra: "x"\n'
        self.assertEqual(self.check(text), 1)

    def test_was_in_order_passes(self):
        text = '- name: "new-label"\n  was: "old-label"\n  color: "FFFFFF"\n  description: "Example"\n'
        self.assertEqual(self.check(text), 0)

    def test_unknown_option_fails(self):
        self.assertEqual(self.sync_labels.main(["--chek"]), 2)

    def test_missing_extra_file_fails(self):
        self.assertEqual(self.sync_labels.main(["--check", "/nonexistent/extra.yml"]), 1)


class ReadonlyBash(unittest.TestCase):
    def test_scoped_bash_counts_as_bash(self):
        self.assertTrue(validate.has_any_bash("Read, Bash(gitleaks*)"))
        self.assertFalse(validate.has_any_bash("Read, Grep, Glob"))


class ReadonlyPersona(unittest.TestCase):
    def check(self, frontmatter: str) -> list[str]:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "finch.md"
            path.write_text(f"---\n{frontmatter}\n---\n\nbody\n")
            return validate.check_file(path)

    def test_new_readonly_persona_needs_no_runtime_config(self):
        # Kilo is gone: a tier-0 bird with a tight tools: line stands on its own.
        self.assertEqual(self.check("name: finch\ntier: 0\ndescription: d\nmodel: haiku\ntools: Read, Grep, Glob"), [])

    def test_readonly_persona_must_set_tools(self):
        self.assertTrue(self.check("name: finch\ntier: 0\ndescription: d\nmodel: haiku"))

    def test_readonly_persona_rejects_write_tools(self):
        self.assertTrue(self.check("name: finch\ntier: 0\ndescription: d\nmodel: haiku\ntools: Read, Edit"))


class WriteCapablePersona(unittest.TestCase):
    def check(self, description: str) -> list[str]:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rook.md"
            path.write_text(
                f"---\nname: rook\ntier: 1\ndescription: {description}\nmodel: sonnet\ntools: Read, Edit, Bash\n---\n"
            )
            return validate.check_file(path)

    def test_explicit_only_description_passes(self):
        self.assertEqual(self.check("Invoke only by name. Implements things."), [])

    def test_general_description_fails(self):
        # A description like this would pull ordinary implementation work
        # away from the main session.
        self.assertTrue(self.check("Implementer. Edits code and opens PRs."))


if __name__ == "__main__":
    unittest.main()


class Flocks(unittest.TestCase):
    GOOD = 'name = "demo"\noperator = "someone"\nrepos = ["org/app"]\n'

    def check(self, toml: str, name: str = "demo", readme: bool = True) -> list[str]:
        with tempfile.TemporaryDirectory() as tmp:
            flock = Path(tmp) / name
            flock.mkdir()
            (flock / "flock.toml").write_text(toml)
            if readme:
                (flock / "README.md").write_text("# demo\n")
            return validate.check_flock(flock)

    def test_shipped_flocks_pass(self):
        for flock in sorted(p for p in validate.FLOCKS_DIR.iterdir() if p.is_dir()):
            with self.subTest(flock=flock.name):
                self.assertEqual(validate.check_flock(flock), [])

    def test_minimal_flock_passes(self):
        self.assertEqual(self.check(self.GOOD), [])

    def test_name_must_match_directory(self):
        self.assertTrue(any("!= directory" in e for e in self.check(self.GOOD, name="other")))

    def test_unknown_key_fails(self):
        self.assertTrue(any("unknown key 'lables'" in e for e in self.check(self.GOOD + "lables = []\n")))

    def test_unknown_nested_key_fails(self):
        errors = self.check(self.GOOD + '[runners]\nself_hosted = true\nlable = "x"\n')
        self.assertTrue(any("runners.lable" in e for e in errors), errors)

    def test_bad_repo_slug_fails(self):
        errors = self.check('name = "demo"\noperator = "someone"\nrepos = ["not-a-slug"]\n')
        self.assertTrue(any("owner/name" in e for e in errors), errors)

    def test_empty_repos_fails(self):
        errors = self.check('name = "demo"\noperator = "someone"\nrepos = []\n')
        self.assertTrue(any("must not be empty" in e for e in errors), errors)

    def test_missing_readme_fails(self):
        self.assertTrue(any("README.md" in e for e in self.check(self.GOOD, readme=False)))

    def test_wrong_type_fails(self):
        errors = self.check(self.GOOD + '[runners]\nself_hosted = "yes"\n')
        self.assertTrue(any("must be a bool" in e for e in errors), errors)


class LabelNames(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("sync_labels", validate.ROOT / "sync_labels.py")
        cls.sync = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.sync)

    def label(self, name: str, was: str | None = None) -> dict:
        return {"name": name, "was": was, "color": "000000", "description": ""}

    def test_shipped_labels_pass(self):
        labels = self.sync.parse_labels(self.sync.LABELS_FILE.read_text())
        self.assertEqual(self.sync.name_errors(labels), [])

    def test_was_is_parsed(self):
        text = '- name: "needs-you"\n  was: "agent:needs-you"\n  color: "D93F0B"\n  description: "x"\n'
        self.assertEqual(self.sync.parse_labels(text)[0]["was"], "agent:needs-you")

    def test_unreadable_names_fail(self):
        for name in ("agent:ready", "Needs You", "needs you", "needs_you", "-x", "x-"):
            with self.subTest(name=name):
                self.assertTrue(self.sync.name_errors([self.label(name)]))

    def test_was_must_not_look_like_a_flag(self):
        self.assertTrue(self.sync.name_errors([self.label("a", was="--bad")]))
        self.assertTrue(self.sync.name_errors([self.label("a", was="-x")]))

    def test_legacy_and_missing_was_pass(self):
        self.assertEqual(self.sync.name_errors([self.label("a", was="agent:a")]), [])
        self.assertEqual(self.sync.name_errors([self.label("a", was=None)]), [])

    def test_duplicates_and_reused_old_names_fail(self):
        self.assertTrue(self.sync.name_errors([self.label("a"), self.label("a")]))
        self.assertTrue(self.sync.name_errors([self.label("a"), self.label("b", was="a")]))
