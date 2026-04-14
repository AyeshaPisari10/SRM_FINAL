"""
Regression: preset Assistant dropdown questions should resolve via route_rules where intended.

Full chat also uses route_llm (Azure), methodology regex, then general LLM — not covered here without mocks.
"""

import re

import pytest

from analytics.nl_analytics import route_rules

# Keep in sync with dashboard/src/components/AssistantChatCore.tsx ASSISTANT_SAMPLE_QUESTIONS
SAMPLES_EXPECT_RULES = [
    "How many open CRITICAL alerts are there?",
    "How many alternates are surfaced for critical suppliers?",
    "List ranked alternates for supplier V001 — backup suppliers and substitutes.",
    "Portfolio summary: supplier count, average risk, and current portfolio risk.",
    "List critical suppliers by overall risk level.",
    "What is our spend at risk for high and critical suppliers?",
]

PO_MONTHLY = "Show the monthly PO operational trend from processed purchase order data."
METHODOLOGY = "What weights are used in the overall risk methodology?"
GENERAL = "Summarize the riskiest suppliers and any obvious concentration themes in our portfolio."

METH_PATTERNS = (
    r"how is .* (calculated|computed|scored|built|derived)",
    r"how does .* (work|calculate|compute)",
    r"how are .* (calculated|computed|scored)",
    r"what (factors|metrics|inputs|signals|drivers) .* (feed|drive|determine)",
    r"methodology",
    r"formula",
    r"explain .* (how|methodology|calculation|scoring)",
    r"what weights",
    r"what .* bands",
    r"what score ranges",
    r"describe .* (lifecycle|process|algorithm)",
    r"where .* (config|codebase|defined)",
)


def _is_methodology(text: str) -> bool:
    lower = text.lower()
    return any(re.search(pat, lower) for pat in METH_PATTERNS)


@pytest.mark.parametrize("question", SAMPLES_EXPECT_RULES)
def test_sample_questions_hit_route_rules(question: str):
    q, _params = route_rules(question)
    assert q is not None, f"expected keyword route for: {question[:80]}…"


def test_po_monthly_has_no_keyword_route():
    assert route_rules(PO_MONTHLY)[0] is None


def test_methodology_goes_to_methodology_branch_not_rules():
    assert route_rules(METHODOLOGY)[0] is None
    assert _is_methodology(METHODOLOGY)


def test_general_narrative_not_top_risk_table():
    q, _ = route_rules(GENERAL)
    assert q is None
