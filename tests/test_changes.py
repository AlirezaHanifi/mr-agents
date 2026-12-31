import unittest

from mr_agents.diffs import changed_line_count
from mr_agents.doc_drift.changes import extract_changes
from mr_agents.models import Change, ChangeKind, FileDiff


def changes(path, *lines):
    return extract_changes([FileDiff(path, "@@ -1 +1 @@\n" + "\n".join(lines) + "\n")])


def changed(path, key, old, new):
    return Change(ChangeKind.VALUE_CHANGED, path, key, old, new)


class ExtractTest(unittest.TestCase):
    def test_value_changed_with_quotes_commas_and_comments(self):
        self.assertEqual(
            changes("a.json", '-  "port": "8080",', '+  "port": "9090",'),
            [changed("a.json", "port", "8080", "9090")],
        )
        self.assertEqual(
            changes("a.yml", "-url: http://x/#a  # old", "+url: 'http://x/#b' # new"),
            [changed("a.yml", "url", "http://x/#a", "http://x/#b")],
        )
        self.assertEqual(
            changes("a.toml", '-x = "a # b"', '+x = "c # d"'),
            [changed("a.toml", "x", "a # b", "c # d")],
        )

    def test_prefixes(self):
        for path, old, new in [
            ("v.yml", "- name_x: 1.0", "- name_x: 2.0"),
            (".env.example", "export name_x=1.0", "export name_x=2.0"),
            ("Dockerfile", "ENV name_x=1.0", "ENV name_x=2.0"),
            ("Dockerfile.gpu", "ARG name_x=1.0", "ARG name_x=2.0"),
        ]:
            with self.subTest(path=path):
                self.assertEqual(
                    changes(path, "-" + old, "+" + new), [changed(path, "name_x", "1.0", "2.0")]
                )

    def test_python_constants_only(self):
        self.assertEqual(
            changes("s.py", "-MAX_JOBS: int = 4", "+MAX_JOBS: int = 8", "-x = 1", "+x = 2"),
            [changed("s.py", "MAX_JOBS", "4", "8")],
        )

    def test_python_lookup_default(self):
        old = '-SIZE = int(os.environ.get("SIZE", "10"))'
        self.assertEqual(
            changes("s.py", old, '+SIZE = int(os.environ.get("SIZE", "20"))'),
            [changed("s.py", "SIZE", "10", "20")],
        )
        self.assertEqual(changes("s.py", old, '+SIZE = _int("SIZE", 10)'), [])
        self.assertEqual(changes("s.py", "-X = load()", "+X = load_all()"), [])

    def test_image_tag_and_repository(self):
        self.assertEqual(
            changes("c.yml", "-  image: gitlab/ce:17.1", "+  image: gitlab/ce:17.2"),
            [changed("c.yml", "gitlab/ce", "17.1", "17.2")],
        )
        self.assertEqual(
            changes("c.yml", "-image: a:1", "+image: b:1"),
            [changed("c.yml", "image", "a:1", "b:1")],
        )
        self.assertEqual(
            changes("Dockerfile", "-FROM python:3.11 AS build", "+FROM python:3.12 AS build"),
            [changed("Dockerfile", "python", "3.11", "3.12")],
        )

    def test_rename_and_removal(self):
        self.assertEqual(
            changes("a.yml", "-timeout: 30s", "+request_timeout: 30s"),
            [Change(ChangeKind.KEY_RENAMED, "a.yml", "timeout", "30s", "30s", "request_timeout")],
        )
        self.assertEqual(
            changes("a.yml", "-legacy: abc", "+# legacy: abc"),
            [Change(ChangeKind.KEY_REMOVED, "a.yml", "legacy", "abc")],
        )

    def test_ignored(self):
        for lines in [
            ("+new_key: 1",),
            ("-# a: 1", "+# a: 2"),
            ("-a: 1", "+a:    1"),
            ('-a: "x"', "+a: x"),
            ("-a: 1", " b: 2", "@@ -9 +9 @@", "+a: 1"),
        ]:
            with self.subTest(lines=lines):
                self.assertEqual(changes("a.yml", *lines), [])
        self.assertEqual(changes("README.md", "-a: 1", "+a: 2"), [])

    def test_repeated_keys_pair_in_order(self):
        found = changes("a.yml", "-  n: 1", "-  n: 2", "+  n: 3", "+  n: 4")
        self.assertEqual([(c.old_value, c.new_value) for c in found], [("1", "3"), ("2", "4")])

    def test_line_count_ignores_headers(self):
        diff = FileDiff("a", "--- a/a\n+++ b/a\n@@ -1 +1 @@\n-x\n+y\n z\n")
        self.assertEqual(changed_line_count([diff]), 2)

    def test_section_comes_from_the_lines_the_diff_shows(self):
        diff = (
            "@@ -1,6 +1,6 @@\n logging:\n   days: 14\n tracing:\n"
            "   sampling: all\n-  days: 14\n+  days: 7\n"
        )
        change = extract_changes([FileDiff("v.yaml", diff)])[0]
        self.assertEqual(change.full_key, "tracing.days")
        toml = "@@ -1,2 +1,2 @@\n [server.http]\n-port = 81\n+port = 82\n"
        self.assertEqual(extract_changes([FileDiff("v.toml", toml)])[0].section, "server.http")
        bare = "@@ -9 +9 @@\n-  days: 14\n+  days: 7\n"
        self.assertEqual(extract_changes([FileDiff("v.yaml", bare)])[0].section, "")


if __name__ == "__main__":
    unittest.main()
