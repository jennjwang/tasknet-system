"""Free checks of the scope rule (no model, no data): python -m pytest -q test_scope.py"""

import json

import pytest

import scope as S
import scope_check as C
import scope_filter as F

AI = S.load("ai")


@pytest.mark.parametrize(
    "text, ok",
    [
        ("Integrate LLMs into customer-facing products.", True),
        ("Generate unit tests with AI coding assistants.", True),
        ("Fine-tune large language models on internal data.", True),
        ("Train machine learning models for fraud detection.", True),
        ("Design and build backend services and application programming interfaces.", False),
        ("Fine-tune the build pipeline.", False),
        ("Maintain email servers and paid media campaigns.", False),
    ],
)
def test_ai_scope_rule(text, ok):
    assert bool(AI.match(text)) == ok


def test_a_scope_is_any_topic(tmp_path):
    """Nothing is specific to AI: another topic is another file."""
    spec = {
        "name": "security",
        "label": "security work",
        "requirement": "The statement must name the security thing.",
        "statement_pattern": r"(?i)\bsecurity\b|vulnerabilit|penetration test",
    }
    p = tmp_path / "security.json"
    p.write_text(json.dumps(spec))
    sec = S.load(str(p))
    assert sec.match("Run penetration tests on web applications.") and not sec.match("Integrate LLMs into products.")
    with pytest.raises(SystemExit):
        S.Scope({"name": "x"})


def test_filter_keeps_only_in_scope_statements():
    rows = [
        {"id": [2026, "a", 0], "tasks": ["Build REST APIs.", "Integrate LLMs into the product."]},
        {"id": [2026, "b", 0], "tasks": ["Write unit tests."]},
    ]
    out = list(F.filter_rows(rows, AI))
    assert [r["id"][1] for r, _ in out] == ["a"] and out[0][0]["tasks"] == ["Integrate LLMs into the product."]


def test_check_flags_a_task_statement_that_left_the_scope():
    task_list = {
        "tree": {
            "heading": "Software Developers",
            "children": [
                {
                    "heading": "Build AI APIs",
                    "children": [{"heading": "g", "statements": [{"statement": "Build APIs for AI agents."}]}],
                },
                {"heading": "Use AI coding tools", "statements": [{"statement": "Write code with Copilot."}]},
            ],
        }
    }
    rows = [
        {"statement": "Design and build backend services.", "task_headings": ["Build AI APIs"]},
        {"statement": "Write code with AI coding assistants.", "task_headings": ["Use AI coding tools"]},
    ]
    C.check(rows, C.members_by_heading(task_list), AI)
    assert [r["scope"] for r in rows] == ["failed", "ok"]
    assert rows[0]["members_in_scope"] == 1.0  # the members are about AI; only the written statement drifted


def test_rewrite_is_kept_only_if_it_passes_the_rule():
    class Fake:
        def __init__(self, replies):
            self.replies = iter(replies)
            self.chat = self
            self.completions = self

        def create(self, **kw):
            text = next(self.replies)
            usage = type("U", (), {"prompt_tokens": 100, "completion_tokens": 20})
            msg = type("M", (), {"content": text})
            return type("R", (), {"usage": usage, "choices": [type("Ch", (), {"message": msg})]})

    new, spend = C.rewrite(
        Fake(["Build backend services.", "Build backend services for AI agents."]), "claude-haiku-5-5", "p", AI
    )
    assert new == "Build backend services for AI agents." and spend > 0
    assert C.rewrite(Fake(["Build backend services."] * 3), "claude-haiku-5-5", "p", AI)[0] is None
