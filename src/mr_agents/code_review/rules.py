"""The rules. Each asks the model one question with fixed answers; code decides what they mean."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Rule:
    id: str
    question: str
    # What the model writes down before it answers. A small model judges a fact it has just
    # stated far better than a bare question. Never posted and never logged.
    first: tuple[tuple[str, str], ...]
    answers: tuple[str, ...]
    report: frozenset[str]  # the answers that lead to a comment
    comment: str  # the only text that is ever posted for this rule


# The examples are about a photo app on purpose: they must not resemble the scenarios.
RULES = {
    rule.id: rule
    for rule in (
        Rule(
            "swallowed-error",
            """\
The marked code catches an error and continues without telling anyone. What is lost?
- "nothing": what was wanted is already the case, or the code goes on with another way to get it.
- "work": something the caller asked for did not happen, and nobody will know.

Examples:
- deleting a temporary thumbnail that does not exist -> nothing
- closing a camera connection that is already closed -> nothing
- keeping a copy in a cache failed, the photo itself is returned -> nothing
- no saved album title, a default title is used -> nothing
- uploading a photo failed -> work
- sending an invitation failed -> work""",
            (
                ("tried", "what the code after try: wanted to do, in 3 to 8 words"),
                ("after_failure", "what the user is left with if it fails, in 3 to 10 words"),
            ),
            ("nothing", "work"),
            frozenset({"work"}),
            "This error is dropped silently, and it looks like real work can get lost. "
            "Could you log it or let it propagate?",
        ),
        Rule(
            "sensitive-log",
            """\
The marked code writes values to a log or to the output. What is the most sensitive value?
Look only at the values that are written, not at the words of the message.
- "secret": a password, token, key or card number, or a whole object that holds one.
- "personal": the name, email, phone, address or birth date of a person, or a whole object that
  holds one, such as a user or a request body.
- "ordinary": anything else. An id, a reason, a count, a duration, a date, a state or an error is
  ordinary, also when it belongs to a person or to a token.

Examples:
- log.info("album %s of %s opened", album_id, user.id) -> album_id, user.id -> ordinary
- log.info("password reset, link valid %d min", link.minutes) -> link.minutes -> ordinary
- log.info("invited %s", guest.email) -> guest.email -> personal
- log.info("new profile %s", profile) -> profile -> personal
- log.debug("login with %s", credentials) -> credentials -> secret""",
            (("values", "the variables or attributes that are written, without the message"),),
            ("secret", "personal", "ordinary"),
            frozenset({"secret", "personal"}),
            "This looks like it writes a secret or personal data to the log. "
            "Could you leave it out or mask it?",
        ),
        Rule(
            "sql-text",
            """\
The marked code puts values into the text of an SQL statement. For each inserted name you see
the line that defines it, then the lines that line depends on. Where do the values come from?
- "fixed": every one ends at a constant in capitals, a list written in the code, or placeholders.
- "outside": at least one ends at a def line (a parameter), a request or a file, or is not shown.

Examples:
- name: for name in ALBUM_TABLES: <- ALBUM_TABLES = ("albums", "photos") -> fixed
- column: column = COLUMNS[key] <- COLUMNS = {"new": "created_at"} -> fixed
- holders: only "?" placeholders, the values are passed separately -> fixed
- title: def find_album(db, title): -> outside
- text: text = title.strip() <- def find_album(db, title): -> outside""",
            (("ends_at", "for each inserted name, where its value ends up coming from"),),
            ("outside", "fixed"),
            frozenset({"outside"}),
            "This builds SQL from a value that may come from outside. "
            "Could you pass it as a query parameter instead?",
        ),
        Rule(
            "hardcoded-secret",
            """\
The marked line gives a fixed text to a name that sounds like a secret. What is that text?
- "real": it looks like a usable password, token or key.
- "placeholder": an obvious example or dummy, such as "changeme" or "your-token".
- "other": not a secret at all, such as a path, a URL, a header or the name of a setting.

Examples:
- ALBUM_KEY = "hT5wq0ZrB2" -> random text -> real
- KEY_FIELD = "album_key" -> name of a field -> other
- KEY_HEADER = "X-Album-Key" -> name of a header -> other
- ALBUM_KEY = "put-your-key-here" -> instruction to fill in -> placeholder""",
            (("subject", "what the text is, in 2 to 6 words, without copying it"),),
            ("real", "placeholder", "other"),
            frozenset({"real"}),
            "This looks like a real secret in the code. If it is, please move it to the secret "
            "store and rotate it: it stays in the git history.",
        ),
    )
}
