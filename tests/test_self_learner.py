from __future__ import annotations

from pathlib import Path
from typing import Any
import pytest

from core.memory_store import MemoryStore
from core.self_learner import SelfLearner


class FakeReflectorLLM:
    async def generate_structured_json(
        self,
        system_instruction: str,
        user_prompt: str,
        response_schema: dict[str, Any],
    ) -> dict[str, Any]:
        return {
            "session_summary": "User practiced past tense around street food.",
            "estimated_cefr_adjustment": "B1",
            "updated_grammar_targets": [
                {
                    "id": "gram_01",
                    "concept": "Preterite vs Imperfect",
                    "category": "avoidance",
                    "mastery_score": 0.90,
                    "unprompted_successes": 3,
                    "last_example_error": "",
                    "stealth_drill_strategy": "Ask about childhood food memories.",
                    "status": "mastered",
                },
                {
                    "id": "gram_02",
                    "concept": "Por vs Para",
                    "category": "explicit_error",
                    "mastery_score": 0.30,
                    "unprompted_successes": 0,
                    "last_example_error": "Gracias por todo para ti",
                    "stealth_drill_strategy": "Ask why they chose their favorite dish.",
                    "status": "active",
                },
            ],
            "updated_vocab_targets": [
                {
                    "word": "sin embargo",
                    "meaning": "however",
                    "source_context": "Code-switched 'but still'",
                    "mastery_score": 0.45,
                    "review_in_hours": 12,
                }
            ],
            "updated_teaching_playbook_md": "# Personalized Teaching Playbook (v2)\n- Keep food analogies.\n",
        }


@pytest.mark.asyncio
async def test_self_learner_updates_mastery_and_playbook(tmp_path: Path) -> None:
    store = MemoryStore(data_dir=tmp_path / "data", prompts_dir=Path("prompts"))
    await store.init()

    user_id = "tg_999"
    await store.initialize_user_files(
        user_id,
        {
            "user_id": user_id,
            "target_language": "Spanish",
            "target_dialect": "Standard",
            "native_languages": ["English"],
            "estimated_cefr": "A2",
            "interests": ["food"],
            "session_count": 1,
        },
    )
    await store.append_message(user_id, "user", "text", "Ayer comí tacos.")
    await store.update_user_state(user_id, turns_since_reflection=5)

    learner = SelfLearner(
        memory=store, llm=FakeReflectorLLM(), prompts_dir=Path("prompts")  # type: ignore[arg-type]
    )
    res = await learner.run_reflection(user_id)
    assert res is not None

    graph = await store.load_weakness_graph(user_id)
    assert len(graph["grammar_targets"]) == 2
    assert graph["grammar_targets"][0]["status"] == "mastered"
    assert graph["grammar_targets"][1]["status"] == "active"
    assert graph["vocab_targets"][0]["word"] == "sin embargo"
    assert "next_review_utc" in graph["vocab_targets"][0]

    profile = await store.load_learner_profile(user_id)
    assert profile["estimated_cefr"] == "B1"
    assert profile["session_count"] == 2

    playbook = await store.load_playbook(user_id)
    assert "Keep food analogies" in playbook

    state = await store.get_user_state(user_id)
    assert state["turns_since_reflection"] == 0
