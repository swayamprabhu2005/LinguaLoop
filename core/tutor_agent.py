from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from config import Settings
from core.llm_client import LLMClient
from core.memory_store import MemoryStore, utc_now, utc_now_iso
from core.self_learner import SelfLearner

logger = logging.getLogger(__name__)


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


class TutorAgent:
    """Loop 1: Real-time conversation, stealth-drilling, voice, and artifact agent."""

    def __init__(
        self,
        settings: Settings,
        memory: MemoryStore,
        llm: LLMClient,
        self_learner: SelfLearner,
    ) -> None:
        self.settings = settings
        self.memory = memory
        self.llm = llm
        self.self_learner = self_learner
        self._bg_tasks: set[asyncio.Task[Any]] = set()

    def _spawn_background_reflection(self, user_id: str) -> None:
        async def _runner() -> None:
            try:
                await self.self_learner.run_reflection(user_id)
            except Exception:
                logger.exception("Background reflection failed for %s", user_id)

        task = asyncio.create_task(_runner())
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    async def start_onboarding(self, user_id: str) -> str:
        """Begin or restart the /start onboarding conversation."""
        await self.memory.update_user_state(
            user_id,
            onboarding_step="awaiting_language",
            onboarding_draft_json="{}",
        )
        return (
            "Welcome to **LinguaLoop**! 🌍\n\n"
            "I'm your self-learning language partner—no boring flashcards, just real chats "
            "and voice notes tailored to your life.\n\n"
            "**1/4:** Which language (and dialect, if any) do you want to practice?\n"
            "*(Example: `Spanish (Latin American)`, `Japanese`, `French`, `German`)*"
        )

    async def _handle_onboarding_step(
        self, user_id: str, text: str, state: dict[str, Any]
    ) -> str:
        step = state.get("onboarding_step", "idle")
        draft = json.loads(state.get("onboarding_draft_json") or "{}")
        cleaned = text.strip()

        if step == "awaiting_language":
            if "(" in cleaned and cleaned.endswith(")"):
                lang, dialect = cleaned.split("(", 1)
                draft["target_language"] = lang.strip()
                draft["target_dialect"] = dialect.rstrip(")").strip() or "Standard"
            else:
                draft["target_language"] = cleaned
                draft["target_dialect"] = "Standard"
            await self.memory.update_user_state(
                user_id,
                onboarding_step="awaiting_level",
                onboarding_draft_json=json.dumps(draft),
            )
            return (
                f"Awesome—**{draft['target_language']}** ({draft['target_dialect']})!\n\n"
                "**2/4:** What's your current level? (`A1` Beginner, `A2` Elementary, "
                "`B1` Intermediate, `B2` Upper-Intermediate, `C1` Advanced, or `unsure`)"
            )

        if step == "awaiting_level":
            upper = cleaned.upper()
            cefr = upper if upper in {"A1", "A2", "B1", "B2", "C1"} else "A2"
            draft["estimated_cefr"] = cefr
            await self.memory.update_user_state(
                user_id,
                onboarding_step="awaiting_native",
                onboarding_draft_json=json.dumps(draft),
            )
            return (
                "**3/4:** What is your native language(s) (so I understand you if you code-switch)?\n"
                "*(Example: `English, Hindi`)*"
            )

        if step == "awaiting_native":
            langs = [x.strip() for x in cleaned.split(",") if x.strip()]
            draft["native_languages"] = langs or ["English"]
            await self.memory.update_user_state(
                user_id,
                onboarding_step="awaiting_interests",
                onboarding_draft_json=json.dumps(draft),
            )
            return (
                "**4/4:** Share 2–3 topics you enjoy talking about in daily life!\n"
                "*(Example: `tech startups, street food, cricket`)*"
            )

        if step == "awaiting_interests":
            interests = [x.strip() for x in cleaned.split(",") if x.strip()]
            profile = {
                "user_id": user_id,
                "target_language": draft.get("target_language", "Spanish"),
                "target_dialect": draft.get("target_dialect", "Standard"),
                "native_languages": draft.get("native_languages", ["English"]),
                "estimated_cefr": draft.get("estimated_cefr", "A2"),
                "daily_goal_minutes": 10,
                "interests": interests or ["daily life", "food", "travel"],
                "correction_tolerance": "gentle_inline",
                "session_count": 1,
                "last_active_utc": utc_now_iso(),
            }
            await self.memory.initialize_user_files(user_id, profile)
            opener = await self.handle_text(
                user_id,
                f"Hi! I just finished setting up my profile. Say hello in {profile['target_language']} "
                f"and ask me a casual opening question about {profile['interests'][0]}.",
                skip_turn_increment=True,
            )
            return (
                "You're all set! Your personalized `teaching_playbook.md` is ready. "
                "Send text or voice notes anytime (use `/stats` or `/brain` to inspect my memory).\n\n"
                f"{opener}"
            )

        return await self.start_onboarding(user_id)

    def _select_active_weaknesses(
        self, weakness_graph: dict[str, Any], limit: int = 2
    ) -> dict[str, Any]:
        active_grammar = [
            g
            for g in weakness_graph.get("grammar_targets", [])
            if g.get("status", "active") == "active"
        ]
        active_grammar.sort(key=lambda x: float(x.get("mastery_score", 0.0)))

        vocab = sorted(
            weakness_graph.get("vocab_targets", []),
            key=lambda x: float(x.get("mastery_score", 0.0)),
        )
        return {
            "grammar_targets": active_grammar[:limit],
            "vocab_targets": vocab[:limit],
        }

    def _build_tutor_system_prompt(
        self,
        profile: dict[str, Any],
        playbook_md: str,
        active_weaknesses: dict[str, Any],
    ) -> str:
        template = (self.settings.prompts_dir / "tutor_system.md").read_text(
            encoding="utf-8"
        )
        return template.format(
            target_language=profile.get("target_language", "Spanish"),
            target_dialect=profile.get("target_dialect", "Standard"),
            learner_profile_json=json.dumps(profile, indent=2, ensure_ascii=False),
            teaching_playbook_md=playbook_md,
            active_weaknesses_json=json.dumps(
                active_weaknesses, indent=2, ensure_ascii=False
            ),
            interests=", ".join(profile.get("interests", [])),
            native_languages=", ".join(profile.get("native_languages", ["English"])),
        )

    async def handle_text(
        self,
        user_id: str,
        text: str,
        modality: str = "text",
        skip_turn_increment: bool = False,
    ) -> str:
        """Process an incoming user message (or transcribed voice note) through Loop 1."""
        state = await self.memory.get_user_state(user_id)
        if not self.memory.is_onboarded(user_id):
            if state.get("onboarding_step", "idle") == "idle":
                return await self.start_onboarding(user_id)
            return await self._handle_onboarding_step(user_id, text, state)

        # Check 30-minute session gap before updating timestamp
        last_dt = _parse_iso(state.get("last_user_msg_utc"))
        turns = int(state.get("turns_since_reflection", 0))
        if last_dt is not None and turns > 0:
            gap_mins = (utc_now() - last_dt).total_seconds() / 60.0
            if gap_mins >= self.settings.session_gap_minutes:
                self._spawn_background_reflection(user_id)

        history = await self.memory.get_recent_messages(user_id, limit=10)
        await self.memory.append_message(user_id, "user", modality, text)

        profile = await self.memory.load_learner_profile(user_id)
        playbook_md = await self.memory.load_playbook(user_id)
        weakness_graph = await self.memory.load_weakness_graph(user_id)
        active_weaknesses = self._select_active_weaknesses(weakness_graph)

        system_prompt = self._build_tutor_system_prompt(
            profile, playbook_md, active_weaknesses
        )
        reply = await self.llm.generate_text(
            system_instruction=system_prompt,
            user_message=text,
            history=history,
        )

        await self.memory.append_message(user_id, "assistant", "text", reply)
        profile["last_active_utc"] = utc_now_iso()
        await self.memory.save_learner_profile(user_id, profile)

        new_turns = turns if skip_turn_increment else turns + 1
        await self.memory.update_user_state(
            user_id,
            turns_since_reflection=new_turns,
            last_user_msg_utc=utc_now_iso(),
        )

        if (
            not skip_turn_increment
            and new_turns >= self.settings.reflect_every_n_turns
        ):
            self._spawn_background_reflection(user_id)

        return reply

    async def handle_voice(
        self, user_id: str, audio_bytes: bytes, mime_type: str = "audio/ogg"
    ) -> str:
        """Transcribe voice note in-memory (no audio persisted) and run Loop 1."""
        if not self.memory.is_onboarded(user_id):
            return await self.start_onboarding(user_id)

        profile = await self.memory.load_learner_profile(user_id)
        template = (self.settings.prompts_dir / "transcribe_voice.md").read_text(
            encoding="utf-8"
        )
        transcribe_prompt = template.format(
            native_languages=", ".join(profile.get("native_languages", ["English"]))
        )
        transcript = await self.llm.transcribe_audio(
            audio_bytes=audio_bytes,
            mime_type=mime_type,
            prompt=transcribe_prompt,
        )
        return await self.handle_text(
            user_id,
            f"[Voice Note Transcript]: {transcript}",
            modality="voice",
        )

    async def handle_image(
        self,
        user_id: str,
        image_bytes: bytes,
        mime_type: str = "image/jpeg",
        caption: str = "",
    ) -> str:
        """FR-6: Real-World Artifact Mode — extract vocab & start roleplay from a photo."""
        if not self.memory.is_onboarded(user_id):
            return await self.start_onboarding(user_id)

        profile = await self.memory.load_learner_profile(user_id)
        target_lang = profile.get("target_language", "Spanish")
        cefr = profile.get("estimated_cefr", "A2")
        prompt = (
            f"The learner (CEFR {cefr}, learning {target_lang}) shared this real-world image "
            f"(caption: '{caption or 'none'}').\n"
            f"1. Extract 3-4 useful {target_lang} vocabulary words/phrases visible or relevant to it "
            f"(with brief English meanings).\n"
            f"2. Start a short, natural 2-sentence roleplay or question in {target_lang} based on this artifact "
            f"so they can practice right away."
        )
        reply = await self.llm.analyze_image(
            image_bytes=image_bytes, mime_type=mime_type, prompt=prompt
        )
        await self.memory.append_message(
            user_id,
            "user",
            "image",
            f"[Shared image artifact. Caption: {caption or 'none'}]",
        )
        await self.memory.append_message(user_id, "assistant", "text", reply)
        return reply
