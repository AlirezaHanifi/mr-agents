import unittest

from doc_drift_agent.docs import MAX_HITS, DocStore, find_hits, is_history, value_pattern
from doc_drift_agent.models import Change, ChangeKind

VERSION = Change(ChangeKind.VALUE_CHANGED, "v.yml", "longhorn_version", "1.13.0", "1.14.2")
TIMEOUT = Change(ChangeKind.VALUE_CHANGED, "a.yml", "session_timeout_seconds", "30", "60")


def lines(change, text, path="d.md"):
    return [h.doc.line for h in find_hits([change], DocStore({path: text}))]


class TokenTest(unittest.TestCase):
    def test_whole_token(self):
        pattern = value_pattern("1.13.0")
        for text in ["1.13.0", "v1.13.0.", "(1.13.0)", "is 1.13.0, ok"]:
            self.assertTrue(pattern.search(text), text)
        for text in ["11.13.0", "1.13.01", "1.13.0.4", "2.1.13.0", "x1.13.0"]:
            self.assertFalse(pattern.search(text), text)


class HitsTest(unittest.TestCase):
    def test_value_and_key_hits(self):
        text = "Chart 1.13.0\nSet LONGHORN_VERSION here\nThe longhorn version is old\nno\n"
        self.assertEqual(lines(VERSION, text), [1, 2, 3])

    def test_generic_value_needs_context(self):
        text = "# Retention\n\nKeep 30 days.\n\n## Session timeout\n\nIt is 30.\n"
        self.assertEqual(lines(TIMEOUT, text), [7, 5])  # value matches first
        self.assertEqual(lines(TIMEOUT, "Keep 30 days.\n| session timeout | 30 |\n"), [2])
        self.assertEqual(lines(TIMEOUT, "The session timeout is thirty seconds."), [1])

    def test_duration_phrasings(self):
        text = "Cut off after half a minute.\nAfter thirty seconds.\nA 30s limit.\n30 days.\n"
        self.assertEqual(lines(TIMEOUT, text), [1, 2, 3])

    def test_rename_ignores_value_only_lines(self):
        rename = Change(ChangeKind.KEY_RENAMED, "a.yml", "port", "8080", "8080", "listen_port")
        text = "Open port 8080.\nSet `port` first.\nport: 8080\n"
        self.assertEqual(lines(rename, text), [2, 3])

    def test_history_documents_are_skipped(self):
        for path in [
            "CHANGELOG.md",
            "docs/history-2.md",
            "RELEASE_NOTES.md",
            "docs/adr/1.md",
            "decisions/a.md",
            "a/postmortems/b.md",
        ]:
            self.assertTrue(is_history(path), path)
            self.assertEqual(lines(VERSION, "1.13.0", path), [])
        self.assertFalse(is_history("docs/adr.md"))

    def test_cap_is_reported(self):
        hits = find_hits([VERSION], DocStore({"d.md": "1.13.0\n" * (MAX_HITS + 5)}))
        self.assertEqual((len(hits), hits.omitted), (MAX_HITS, 5))


class StoreTest(unittest.TestCase):
    store = DocStore({"d.md": "# Top\n\n```\n# not a heading\nx\n```\n- a one\n- b two\n"})

    def test_line_window_heading_passage(self):
        self.assertIsNone(self.store.line("d.md", 99))
        self.assertEqual([d.line for d in self.store.window("d.md", 0, 2)], [1, 2])
        self.assertEqual(self.store.heading("d.md", 5), "# Top")
        self.assertEqual(self.store.passage("d.md", 8), "# Top\n- b two")

    def test_search_falls_back_to_distinctive_words(self):
        store = DocStore({"d.md": "uses longhorn_version here\nother\n"})
        found = store.search("which longhorn_version do we run today", 5)
        self.assertEqual([d.line for d in found], [1])
        self.assertEqual(store.search("zzz qqq", 5), [])

    def test_same_key_of_another_block_is_no_hit(self):
        change = Change(ChangeKind.VALUE_CHANGED, "v", "days", "14", "7", section="api.tracing")
        docs = {
            "d.md": "`logging.days` is 14\n\n`tracing.days` is 14\n\n`x.api.tracing.days` is 14\n"
        }
        self.assertEqual([h.doc.line for h in find_hits([change], DocStore(docs))], [3, 5])

    def test_a_line_with_the_new_value_is_up_to_date(self):
        change = Change(ChangeKind.VALUE_CHANGED, "v", "max_items", "600", "700")
        docs = {
            "d.md": "`max_items` is 700\n\n`max_items` went from 600 to 700\n\n`max_items` is 600\n"
        }
        self.assertEqual([h.doc.line for h in find_hits([change], DocStore(docs))], [3, 5])


if __name__ == "__main__":
    unittest.main()
