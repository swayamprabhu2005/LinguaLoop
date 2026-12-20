from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Awaitable, Callable

from config import Settings
from core.llm_client import LLMClient
from core.memory_store import MemoryStore, utc_now

logger = logging.getLogger(__name__)


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


class ProactiveScheduler:
    """Background spaced-repetition nudge scheduler for Telegram."""

    def __init__(
        self,
        settings: Settings,
        memory: MemoryStore,
        llm: LLMClient,
        send_callback: Callable[[str, str], Awaitable[None]],
    ) -> None:
        self.settings = settings
        self.memory = memory
        self.llm = llm
        self.send_callback = send_callback
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_loop())

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await self.run_once()
            except Exception:
                logger.exception("Error in ProactiveScheduler tick")
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(),
                    timeout=self.settings.scheduler_poll_seconds,
                )
            except asyncio.TimeoutError:
                pass

    async def run_once(self) -> int:
        """Check all users for due spaced-repetition items and send nudges."""
        now = utc_now()
        sent_count = 0
        template = (self.settings.prompts_dir / "nudge_system.md").read_text(
            encoding="utf-8"
        )

        for user_id in self.memory.list_onboarded_users():
            if not await self.memory.can_send_nudge_today(
                user_id, self.settings.max_daily_nudges
            ):
                continue

            graph = await self.memory.load_weakness_graph(user_id)
            due_vocab = None
            due_grammar = None

            for v in graph.get("vocab_targets", []):
                dt = _parse_iso(v.get("next_review_utc"))
                if dt is not None and dt <= now:
                    due_vocab = v
                    break

            if due_vocab is None:
                for g in graph.get("grammar_targets", []):
                    dt = _parse_iso(g.get("next_review_utc"))
                    if dt is not None and dt <= now:
                        due_grammar = g
                        break

            if due_vocab is None and due_grammar is None:
                continue

            profile = await self.memory.load_learner_profile(user_id)
            prompt = template.format(
                target_language=profile.get("target_language", "Spanish"),
                target_word=due_vocab["word"] if due_vocab else "",
                meaning=due_vocab["meaning"] if due_vocab else "",
                target_concept=due_grammar["concept"] if due_grammar else "",
                interests=", ".join(profile.get("interests", ["daily life"])),
            )

            nudge_text = await self.llm.generate_text(
                system_instruction="You are LinguaLoop, a warm bilingual friend.",
                user_message=prompt,
            )
            if not nudge_text:
                continue

            await self.send_callback(user_id, nudge_text)
            await self.memory.append_message(
                user_id, "assistant", "nudge", nudge_text
            )
            await self.memory.record_nudge_sent(user_id)

            # Push next_review_utc forward 24h so it doesn't re-trigger immediately
            next_ts = (now + timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
            if due_vocab is not None:
                due_vocab["next_review_utc"] = next_ts
            elif due_grammar is not None:
                due_grammar["next_review_utc"] = next_ts
            await self.memory.save_weakness_graph(user_id, graph)
            sent_count += 1

        return sent_count
