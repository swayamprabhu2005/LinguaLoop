from __future__ import annotations

from pathlib import Path
import pytest

from core.memory_store import MemoryStore


@pytest.mark.asyncio
async def test_memory_store_lifecycle(tmp_path: Path) -> None:
    prompts_dir = Path("prompts")
    store = MemoryStore(data_dir=tmp_path / "data", prompts_dir=prompts_dir)
    await store.init()

    user_id = "tg_12345"
    assert not store.is_onboarded(user_id)

    profile = {
        "user_id": user_id,
        "target_language": "Spanish",
        "target_dialect": "Latin American",
        "native_languages": ["English"],
        "estimated_cefr": "A2",
        "interests": ["food", "tech"],
        "session_count": 1,
    }
    await store.initialize_user_files(user_id, profile)
    assert store.is_onboarded(user_id)
    assert user_id in store.list_onboarded_users()

    loaded_profile = await store.load_learner_profile(user_id)
    assert loaded_profile["target_language"] == "Spanish"

    playbook = await store.load_playbook(user_id)
    assert "Personalized Teaching Playbook" in playbook

    await store.append_message(user_id, "user", "text", "Hola amigo")
    await store.append_message(user_id, "assistant", "text", "¡Hola! ¿Qué tal?")
    recent = await store.get_recent_messages(user_id, limit=5)
    assert len(recent) == 2
    assert recent[0]["content"] == "Hola amigo"

    assert await store.can_send_nudge_today(user_id, max_daily_nudges=1)
    await store.record_nudge_sent(user_id)
    assert not await store.can_send_nudge_today(user_id, max_daily_nudges=1)
