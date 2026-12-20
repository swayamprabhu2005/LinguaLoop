from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
import pytest

from config import Settings
from core.memory_store import MemoryStore
from core.scheduler import ProactiveScheduler
from core.self_learner import SelfLearner
from core.tutor_agent import TutorAgent


class FakeLLM:
    def __init__(self) -> None:
        self.reflect_called = False

    async def generate_text(
        self,
        system_instruction: str,
        user_message: str,
        history: list[dict[str, str]] | None = None,
    ) -> str:
        return "¡Qué bien! ¿Qué comiste ayer?"

    async def transcribe_audio(
        self, audio_bytes: bytes, mime_type: str, prompt: str
    ) -> str:
        return "Hola, ayer [pause] I went al mercado. [Audio note: Hesitated on past tense]"

    async def analyze_image(
        self, image_bytes: bytes, mime_type: str, prompt: str
    ) -> str:
        return "Vocab: la cuenta (the bill). ¿Qué vas a pedir?"

    async def generate_structured_json(
        self,
        system_instruction: str,
        user_prompt: str,
        response_schema: dict[str, Any],
    ) -> dict[str, Any]:
        self.reflect_called = True
        return {
            "session_summary": "Good practice.",
            "estimated_cefr_adjustment": "no_change",
            "updated_grammar_targets": [],
            "updated_vocab_targets": [],
            "updated_teaching_playbook_md": "# Playbook v2\n- Keep it brief.",
        }


@pytest.mark.asyncio
async def test_onboarding_voice_and_auto_reflection(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        prompts_dir=Path("prompts"),
        reflect_every_n_turns=2,
    )
    store = MemoryStore(data_dir=settings.data_dir, prompts_dir=settings.prompts_dir)
    await store.init()

    llm = FakeLLM()
    learner = SelfLearner(memory=store, llm=llm, prompts_dir=settings.prompts_dir)  # type: ignore[arg-type]
    tutor = TutorAgent(settings=settings, memory=store, llm=llm, self_learner=learner)  # type: ignore[arg-type]

    uid = "tg_42"
    r0 = await tutor.start_onboarding(uid)
    assert "1/4" in r0
    r1 = await tutor.handle_text(uid, "Spanish (Latin American)")
    assert "2/4" in r1
    r2 = await tutor.handle_text(uid, "A2")
    assert "3/4" in r2
    r3 = await tutor.handle_text(uid, "English, Hindi")
    assert "4/4" in r3
    r4 = await tutor.handle_text(uid, "food, startups")
    assert "teaching_playbook.md" in r4
    assert store.is_onboarded(uid)

    # Turn 1: Voice note
    v_reply = await tutor.handle_voice(uid, b"fake-ogg-bytes", "audio/ogg")
    assert "¡Qué bien!" in v_reply

    # Turn 2: Text -> triggers async reflection (reflect_every_n_turns=2)
    await tutor.handle_text(uid, "Comí tacos.")
    await asyncio.sleep(0.05)
    assert llm.reflect_called


@pytest.mark.asyncio
async def test_scheduler_sends_due_nudge(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        prompts_dir=Path("prompts"),
        max_daily_nudges=1,
    )
    store = MemoryStore(data_dir=settings.data_dir, prompts_dir=settings.prompts_dir)
    await store.init()

    uid = "tg_77"
    await store.initialize_user_files(
        uid,
        {
            "user_id": uid,
            "target_language": "Spanish",
            "interests": ["cricket"],
        },
    )
    await store.save_weakness_graph(
        uid,
        {
            "grammar_targets": [],
            "vocab_targets": [
                {
                    "word": "sin embargo",
                    "meaning": "however",
                    "mastery_score": 0.4,
                    "next_review_utc": "2020-01-01T00:00:00Z",
                }
            ],
        },
    )

    sent: list[tuple[str, str]] = []

    async def fake_send(user_id: str, text: str) -> None:
        sent.append((user_id, text))

    scheduler = ProactiveScheduler(
        settings=settings,
        memory=store,
        llm=FakeLLM(),  # type: ignore[arg-type]
        send_callback=fake_send,
    )
    count = await scheduler.run_once()
    assert count == 1
    assert len(sent) == 1
    assert sent[0][0] == uid

    # Second run same day is capped by max_daily_nudges=1
    count2 = await scheduler.run_once()
    assert count2 == 0
