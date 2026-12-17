"""A scope is a named topic filter for a task list built from a subset of statements (for example the AI task list).

A scope file (scopes/<name>.json) holds: name, label (what the list is about), requirement (one sentence for the writer: what
every task statement of this list must name) and statement_pattern (a regular expression; a statement is in scope when it
matches). The same pattern is used at both ends of a build, so the list cannot drift out of its topic:

    scope_filter.py   before the build: keeps only in-scope statements
    scope_check.py    after the build: every written task statement must be in scope, else it is rewritten

Nothing here is specific to one topic or occupation. A list with no scope skips both steps.
"""

import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))


class Scope:
    def __init__(self, spec: dict):
        for k in ("name", "label", "requirement", "statement_pattern"):
            if not spec.get(k):
                raise SystemExit(f"STOP: scope is missing '{k}'")
        self.name, self.label, self.requirement = spec["name"], spec["label"], spec["requirement"]
        self.pattern = re.compile(spec["statement_pattern"])

    def match(self, text: str):
        """The first in-scope term of the text, or None."""
        m = self.pattern.search(text or "")
        return m.group(0) if m else None


def load(name_or_path: str) -> Scope:
    """A scope by name (scopes/<name>.json next to this file) or by path."""
    path = name_or_path if os.path.exists(name_or_path) else os.path.join(HERE, "scopes", f"{name_or_path}.json")
    if not os.path.exists(path):
        raise SystemExit(f"STOP: no scope file {path}")
    return Scope(json.load(open(path)))
