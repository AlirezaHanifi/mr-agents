import json
import unittest
from pathlib import Path

from mr_agents import registry
from mr_agents.code_review import render
from mr_agents.code_review.agent import Issue, ReviewReport, review
from mr_agents.code_review.candidates import MAX_CANDIDATES, find_candidates
from mr_agents.code_review.rules import RULES
from mr_agents.code_review.scenarios import expected_places, load_cases, merge_request
from mr_agents.llm import LLMError
from mr_agents.models import FileDiff, MergeRequest, Outcome
from mr_agents.scenarios import load_base
from tests.fakes import FakeClient, call

ROOT = Path(__file__).resolve().parents[1] / "scenarios"


def added(*lines, path="app/a.py", start=1):
    body = "".join(f"+{line}\n" for line in lines)
    return FileDiff(path, f"@@ -0,0 +{start},{len(lines)} @@\n{body}")


def rules(*lines, path="app/a.py"):
    return [(c.line, c.rule) for c in find_candidates([added(*lines, path=path)])[0]]


def merge(*diffs):
    return MergeRequest("t", "d", "a" * 40, diffs, {})


def answer(word):
    return call("answer", {"subject": "x", "answer": word})


SQL = 'db.execute(f"SELECT * FROM t WHERE id = {key}")'


class CandidatesTest(unittest.TestCase):
    def test_line_numbers_follow_the_new_file(self) -> None:
        diff = FileDiff("a.py", f"@@ -10,3 +20,4 @@ def f():\n a = 1\n-old\n+new\n+{SQL}\n b\n")
        self.assertEqual([c.line for c in find_candidates([diff])[0]], [22])

    def test_only_added_lines_count(self) -> None:
        diff = FileDiff("a.py", f"@@ -1,2 +1,2 @@\n {SQL}\n-x\n+y\n")
        self.assertEqual(find_candidates([diff]), ([], 0))

    def test_swallowed_errors(self) -> None:
        found = [(2, "swallowed-error")]
        self.assertEqual(rules("try:", "except E:", "    # why", "    pass"), found)
        self.assertEqual(rules("try:", "except (A, B) as e: pass"), found)
        self.assertEqual(rules("try:", "except E:", "    raise"), [])
        self.assertEqual(rules("try:", "except E:", "    return fallback()"), [])

    def test_logs_need_a_value(self) -> None:
        self.assertEqual(rules('log.info("password changed")'), [])
        self.assertEqual(rules('log.info("user %s", user)'), [(1, "sensitive-log")])
        self.assertEqual(rules("log.info(", '    f"user {user}"', ")"), [(1, "sensitive-log")])

    def test_sql(self) -> None:
        self.assertEqual(rules(SQL), [(1, "sql-text")])
        self.assertEqual(rules('db.execute("SELECT * FROM t WHERE id = ?", (key,))'), [])

    def test_sql_origins_are_followed_to_a_constant_or_a_parameter(self) -> None:
        lines = [
            'TABLES = ("a", "b")',
            "def f(db, key):",
            "    for table in TABLES:",
            '        db.execute(f"DELETE FROM {table} WHERE id = {key}")',
        ]
        (found,) = find_candidates([added(*lines)])[0]
        self.assertEqual(
            found.origins,
            ('table: for table in TABLES: <- TABLES = ("a", "b")', "key: def f(db, key):"),
        )
        (found,) = find_candidates([added('db.execute("DELETE FROM t WHERE id = %s" % key)')])[0]
        self.assertEqual(found.origins, ("key: not shown",))

    def test_a_listed_value_and_placeholders_do_not_count_as_parameters(self) -> None:
        lines = [
            'COLUMNS = {"new": "created_at"}',
            'def f(db, ids, key="new"):',
            "    order = COLUMNS[key]",
            '    marks = ",".join("?" for _ in ids)',
            '    db.execute(f"SELECT * FROM t WHERE id IN ({marks}) ORDER BY {order}", ids)',
        ]
        (found,) = find_candidates([added(*lines)])[0]
        self.assertFalse([origin for origin in found.origins if "def f" in origin])

    def test_removing_a_file_that_is_gone_is_not_an_issue(self) -> None:
        tail = ("except FileNotFoundError:", "    pass")
        self.assertEqual(rules("try:", "    os.unlink(path)", *tail), [])
        found = rules("try:", "    os.unlink(path)", "    pay()", *tail)
        self.assertEqual(found, [(4, "swallowed-error")])

    def test_secrets(self) -> None:
        found = [(1, "hardcoded-secret")]
        self.assertEqual(rules('DB_PASSWORD = "hunter2222"'), found)
        self.assertEqual(rules("  dbPassword: hunter2222", path="values.yaml"), found)
        self.assertEqual(rules('URL = "postgres://app:hunter22@db/app"'), found)
        self.assertEqual(rules('TOKEN = os.environ["TOKEN"]'), [])
        self.assertEqual(rules("  password: ${DB_PASSWORD}", path="values.yaml"), [])
        self.assertEqual(rules("password: hunter2222", path="README.md"), [])


class ReviewTest(unittest.TestCase):
    def test_the_answer_decides(self) -> None:
        report = review(merge(added(SQL, SQL)), FakeClient(answer("outside"), answer("fixed")))
        self.assertEqual(report.outcome, Outcome.COMMENTED)
        self.assertEqual([i.line for i in report.issues], [1])
        self.assertEqual([i.line for i in report.cleared], [2])

    def test_no_candidate_means_no_model_call(self) -> None:
        self.assertEqual(
            review(merge(added("x = 1")), FakeClient()).outcome, Outcome.NOTHING_TO_REVIEW
        )

    def test_an_unknown_answer_is_asked_again_then_counts_as_unchecked(self) -> None:
        good = review(merge(added(SQL)), FakeClient(answer("looks good"), answer("fixed")))
        self.assertEqual((good.outcome, good.steps), (Outcome.NO_ISSUES, 2))
        bad = review(merge(added(SQL)), FakeClient(call("answer", "{"), call("answer", "[]")))
        self.assertEqual((bad.outcome, bad.unchecked), (Outcome.MODEL_ERROR, 1))

    def test_a_model_failure_and_too_many_places_are_not_silence(self) -> None:
        failed = review(merge(added(SQL)), FakeClient(LLMError("timeout")))
        self.assertEqual((failed.outcome, failed.error), (Outcome.MODEL_ERROR, "timeout"))
        many = [SQL] * (MAX_CANDIDATES + 3)
        report = review(merge(added(*many)), FakeClient(*[answer("fixed")] * MAX_CANDIDATES))
        self.assertEqual((report.outcome, report.unchecked), (Outcome.DIFF_TOO_LARGE, 3))

    def test_the_comment_and_the_log_never_contain_the_code(self) -> None:
        line = 'API_KEY = "q7Vd2mXz9LwR4tBn"'
        report = review(merge(added(line)), FakeClient(answer("real")))
        agent = registry.AGENTS["code-review"]
        text = (
            json.dumps(agent.card(report).to_json())
            + agent.threads(report)[0].body
            + json.dumps(agent.describe(report))
            + " ".join(agent.explain(report))
        )
        self.assertIn("app/a.py", text)
        self.assertNotIn("q7Vd2mXz", text)

    def test_a_hostile_path_stays_inside_its_code_span(self) -> None:
        issue = Issue("a`\n@all /close.py", 1, "sql-text", "outside")
        body = render.body(ReviewReport(Outcome.COMMENTED, [issue]))
        self.assertIn("``a` @all /close.py``", body)

    def test_a_thread_key_survives_a_moved_line_and_carries_no_secret(self) -> None:
        def keys(*lines, start=1):
            report = review(
                merge(added(*lines, start=start)), FakeClient(*[answer("real")] * len(lines))
            )
            return [issue.key for issue in report.issues]

        one = 'API_KEY = "q7Vd2mXz9LwR4tBn"'
        self.assertEqual(keys(one), keys(one, start=40))
        self.assertEqual(keys(one), keys('API_KEY = "another-value-9"'))
        self.assertEqual(len(set(keys(one, one))), 2)

    def test_an_unchanged_line_keeps_its_old_number(self) -> None:
        diff = FileDiff("a.py", "@@ -5,4 +5,4 @@\n try:\n-    old()\n except E:\n+    pass\n x\n")
        (found,) = find_candidates([diff])[0]
        self.assertEqual((found.line, found.old_line), (6, 7))

    def test_cards(self) -> None:
        for outcome in (Outcome.NOTHING_TO_REVIEW, Outcome.NO_ISSUES, Outcome.DIFF_TOO_LARGE):
            filled = render.card(ReviewReport(outcome))
            self.assertTrue(filled.summary and filled.todo)
        for rule in RULES.values():
            for word in set(rule.answers) - rule.report:
                fine = ReviewReport(Outcome.NO_ISSUES, cleared=[Issue("a.py", 1, rule.id, word)])
                self.assertIn("fine", render.card(fine).details[0])


class ScenariosTest(unittest.TestCase):
    def test_every_expected_place_can_be_found(self) -> None:
        base = load_base(ROOT)
        for holdout in (False, True):
            for case in load_cases(ROOT, holdout):
                candidates, omitted = find_candidates(merge_request(base, case).diffs)
                places = {(c.path, c.line, c.rule) for c in candidates}
                with self.subTest(holdout=holdout):  # no names: the held-out set stays blind
                    self.assertFalse(omitted or expected_places(base, case) - places)

    def test_rules_have_a_silent_and_a_reported_answer(self) -> None:
        for rule in RULES.values():
            self.assertTrue(rule.report < set(rule.answers))


if __name__ == "__main__":
    unittest.main()
