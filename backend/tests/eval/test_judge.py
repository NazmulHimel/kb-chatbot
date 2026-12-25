"""Check the judge with answers whose verdict is known. Asks the real model: pytest -m eval"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from kbbot.core.config import get_settings
from tests.eval.dataset import EVAL_DIR, load_questions, run_reference, seed_eval_shop
from tests.eval.judge import JUDGE_MODEL, Judge, reference_text
from tests.eval.pacing import PacedLLM, PacedTransport

QUESTIONS = {q.id: q for q in load_questions()}
CASES: list[dict[str, Any]] = yaml.safe_load(
    (EVAL_DIR / "judge_cases.yaml").read_text(encoding="utf-8")
)


def test_the_cases_are_usable() -> None:
    assert all(case["question"] in QUESTIONS for case in CASES)
    wrong = [case for case in CASES if not case["correct"]]
    assert len(CASES) >= 20
    assert len(wrong) >= 12


@pytest.mark.eval
async def test_the_judge_is_right(tmp_path: Path) -> None:
    settings = get_settings()
    if settings.llm.api_key is None:
        pytest.skip("KBBOT_LLM__API_KEY is not set")
    shop = tmp_path / "shop.db"
    seed_eval_shop(shop)
    llm = PacedLLM(settings.llm, model=JUDGE_MODEL, transport=PacedTransport())
    judge = Judge(llm)
    mistakes: list[str] = []
    try:
        for case in CASES:
            question = QUESTIONS[case["question"]]
            result = await run_reference(shop, question.sql) if question.sql else None
            verdict = await judge.grade(
                question,
                reference=reference_text(question, result),
                answer=case["answer"],
                sources=[*question.evidence, *case.get("sources", ())],
            )
            if verdict.correct is not case["correct"]:
                mistakes.append(f"{question.id}: {case['answer']}\n   judge: {verdict}")
    finally:
        await llm.aclose()
    assert not mistakes, "\n".join(mistakes)
