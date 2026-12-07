"""board_no_change.py (#1489, code review of #1552): a branch whose only
differences from its base are files added on it and left empty is
unchanged; anything else is a change; an unreadable comparison is exit 2."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import board_no_change  # noqa: E402


def git(repo, *args):
    return subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@t",
                           "-c", "commit.gpgsign=false"] + list(args),
                          capture_output=True, check=True, text=True).stdout.strip()


class NoChange(unittest.TestCase):
    def setUp(self):
        self.repo = tempfile.mkdtemp()
        git(self.repo, "init", "-q")
        self.write("kept.txt", "on main\n")
        self.write("other.txt", "also on main\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "base")
        self.base = git(self.repo, "rev-parse", "HEAD")
        self.cwd = os.getcwd()
        os.chdir(self.repo)

    def tearDown(self):
        os.chdir(self.cwd)
        shutil.rmtree(self.repo, ignore_errors=True)

    def write(self, path, text):
        full = os.path.join(self.repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as fh:
            fh.write(text)

    def commit(self, msg="c"):
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "--allow-empty", "-m", msg)

    def verdict(self):
        return board_no_change.main(["--base-sha", self.base])

    def test_tree_equals_base(self):
        self.commit()
        self.assertEqual(self.verdict(), 0)

    def test_added_then_emptied_is_no_change(self):
        # The fixer adds a file, finds the blocker, and can only empty it.
        self.write("new/fix.py", "print('rebuilt the blocker')\n")
        self.commit("work")
        self.write("new/fix.py", "")
        self.write("new/other.py", "")
        self.commit("undo")
        self.assertEqual(self.verdict(), 0)

    def test_added_empty_executable_is_no_change(self):
        self.write("run.sh", "")
        os.chmod(os.path.join(self.repo, "run.sh"), 0o755)
        self.commit()
        self.assertEqual(self.verdict(), 0)

    def test_added_whitespace_only_is_a_change(self):
        self.write("new.py", "\n")
        self.commit()
        self.assertEqual(self.verdict(), 1)

    def test_added_with_content_is_a_change(self):
        self.write("new.py", "x = 1\n")
        self.commit()
        self.assertEqual(self.verdict(), 1)

    def test_base_file_emptied_is_a_change(self):
        self.write("kept.txt", "")
        self.commit()
        self.assertEqual(self.verdict(), 1)

    def test_base_file_deleted_is_a_change(self):
        os.remove(os.path.join(self.repo, "kept.txt"))
        self.commit()
        self.assertEqual(self.verdict(), 1)

    def test_rename_then_emptied_is_a_change(self):
        # A rename is a delete and an add; the delete is a change.
        git(self.repo, "mv", "kept.txt", "moved.txt")
        self.write("moved.txt", "")
        self.commit()
        self.assertEqual(self.verdict(), 1)

    def test_empty_added_alongside_real_change_is_a_change(self):
        self.write("new.py", "")
        self.write("other.txt", "changed\n")
        self.commit()
        self.assertEqual(self.verdict(), 1)

    def test_unknown_base_is_unreadable(self):
        self.assertEqual(board_no_change.main(["--base-sha", "0" * 40]), 2)


if __name__ == "__main__":
    unittest.main()
