import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from mr_agents import checkout


class CheckoutTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.git("init", "-q")
        self.write("a.yml", "a: 1\nb: 2\n")
        self.write("old name.txt", "same\n" * 9)
        self.write("gone.yml", "x: 1\n")
        self.base = self.commit()

    def git(self, *args: str) -> str:
        identity = ("-c", "user.name=t", "-c", "user.email=t@example.com")
        options = (*identity, "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null")
        command = ["git", *options, *args]
        return subprocess.run(
            command, cwd=self.root, check=True, capture_output=True, text=True
        ).stdout.strip()

    def write(self, path: str, text: str) -> None:
        (self.root / path).write_text(text, "utf-8")

    def commit(self) -> str:
        self.git("add", "-A")
        self.git("commit", "-qm", "x")
        return self.git("rev-parse", "HEAD")

    def diffs(self) -> dict[str, str]:
        found = checkout.diffs(self.root, self.base, self.commit())
        return {item.path: item.diff for item in found}

    def test_only_hunks_of_changed_added_and_deleted_files(self) -> None:
        self.write("a.yml", "a: 1\nb: 3\n")
        self.write("new.yml", "diff --git a/x b/x\n@@ no hunk\n")
        (self.root / "gone.yml").unlink()
        found = self.diffs()
        self.assertEqual(found["a.yml"], "@@ -1,2 +1,2 @@\n a: 1\n-b: 2\n+b: 3\n")
        self.assertEqual(found["new.yml"], "@@ -0,0 +1,2 @@\n+diff --git a/x b/x\n+@@ no hunk\n")
        self.assertEqual(found["gone.yml"], "@@ -1 +0,0 @@\n-x: 1\n")

    def test_a_rename_uses_the_new_path_and_a_binary_file_has_no_diff(self) -> None:
        self.git("mv", "old name.txt", "نام تازه.txt")
        (self.root / "logo.png").write_bytes(b"\x00\x01")
        self.assertEqual(self.diffs(), {"logo.png": "", "نام تازه.txt": ""})

    def test_attributes_in_the_merge_request_cannot_hide_a_file(self) -> None:
        self.write(".gitattributes", "*.yml -diff\n")
        self.write("a.yml", "a: 1\nb: 3\n")
        self.assertIn("+b: 3", self.diffs()["a.yml"])

    def test_a_missing_commit_is_a_typed_error(self) -> None:
        with self.assertRaises(checkout.CheckoutError):
            checkout.diffs(self.root, "0" * 40, self.base)

    def test_markdown_files_without_links_and_large_ones(self) -> None:
        self.write("README.MD", "# hi\n")
        self.write("big.md", "x" * 50)
        (self.root / "bad.md").write_bytes(b"\xff ok")
        (self.root / "link.md").symlink_to("/etc/hosts")
        self.commit()
        self.write("untracked.md", "no")
        with mock.patch.object(checkout, "MAX_DOC_BYTES", 40), mock.patch("builtins.print"):
            docs = checkout.markdown_files(self.root)
        self.assertEqual(docs, {"README.MD": "# hi\n", "bad.md": "\ufffd ok"})


if __name__ == "__main__":
    unittest.main()
