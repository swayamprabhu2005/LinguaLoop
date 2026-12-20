from __future__ import annotations

import json
import logging
from datetime import timedelta
from pathlib import Path
from typing import Any

from core.llm_client import LLMClient
from core.memory_store import MemoryStore, utc_now, utc_now_iso

logger = logging.getLogger(__name__)

REFLECTOR_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "session_summary": {
            "type": "string",
            "description": "1-2 sentence summary of what the user talked about and how they performed.",
        },
        "estimated_cefr_adjustment": {
            "type": "string",
            "enum": ["A1", "A2", "B1", "B2", "C1", "no_change"],
        },
        "updated_grammar_targets": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "concept": {"type": "string"},
                    "category": {
                        "type": "string",
                        "enum": ["explicit_error", "avoidance"],
                    },
                    "mastery_score": {"type": "number"},
                    "unprompted_successes": {"type": "integer"},
                    "last_example_error": {"type": "string"},
                    "stealth_drill_strategy": {"type": "string"},
                    "status": {"type": "string", "enum": ["active", "mastered"]},
                },
                "required": [
                    "id",
                    "concept",
                    "category",
                    "mastery_score",
                    "unprompted_successes",
                    "stealth_drill_strategy",
                    "status",
                ],
            },
        },
        "updated_vocab_targets": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "word": {"type": "string"},
                    "meaning": {"type": "string"},
                    "source_context": {"type": "string"},
                    "mastery_score": {"type": "number"},
                    "review_in_hours": {"type": "integer"},
                },
                "required": ["word", "meaning", "mastery_score", "review_in_hours"],
            },
        },
        "updated_teaching_playbook_md": {
            "type": "string",
            "description": "The complete rewritten Markdown playbook of personalized rules for the tutor agent.",
        },
    },
    "required": [
        "session_summary",
        "estimated_cefr_adjustment",
        "updated_grammar_targets",
        "updated_vocab_targets",
        "updated_teaching_playbook_md",
    ],
}


def _clamp_score(score: float) -> float:
    return round(max(0.0, min(1.0, float(score))), 3)


class SelfLearner:
    """Loop 2: Asynchronous self-learning reflector and playbook updater."""

    def __init__(
        self, memory: MemoryStore, llm: LLMClient, prompts_dir: Path
    ) -> None:
        self.memory = memory
        self.llm = llm
        self.prompts_dir = Path(prompts_dir)

    def _load_prompt_template(self) -> str:
        return (self.prompts_dir / "reflector_system.md").read_text(encoding="utf-8")

    async def run_reflection(self, user_id: str) -> dict[str, Any] | None:
        """Audit recent turns, update weakness_graph.json, and rewrite teaching_playbook.md."""
        if not self.memory.is_onboarded(user_id):
            return None

        recent = await self.memory.get_recent_messages(user_id, limit=10)
        if not recent:
            return None

        profile = await self.memory.load_learner_profile(user_id)
        weakness_graph = await self.memory.load_weakness_graph(user_id)
        playbook_md = await self.memory.load_playbook(user_id)

        transcript_lines = [
            f"[{m['role'].upper()} | {m['modality']}]: {m['content']}"
            for m in recent
        ]
        recent_transcript = "\n".join(transcript_lines)

        template = self._load_prompt_template()
        prompt = template.format(
            learner_profile_json=json.dumps(profile, indent=2, ensure_ascii=False),
            weakness_graph_json=json.dumps(
                weakness_graph, indent=2, ensure_ascii=False
            ),
            teaching_playbook_md=playbook_md,
            recent_transcript=recent_transcript,
            estimated_cefr=profile.get("estimated_cefr", "A2"),
            native_languages=", ".join(profile.get("native_languages", ["English"])),
            target_language=profile.get("target_language", "Spanish"),
        )

        result = await self.llm.generate_structured_json(
            system_instruction="You are LinguaLoop's Self-Learning Meta-Coach. Return ONLY valid JSON.",
            user_prompt=prompt,
            response_schema=REFLECTOR_RESPONSE_SCHEMA,
        )

        now = utc_now()
        existing_exposures = {
            g.get("id", g.get("concept")): int(g.get("exposures", 0))
            for g in weakness_graph.get("grammar_targets", [])
        }

        reconciled_grammar: list[dict[str, Any]] = []
        for item in result.get("updated_grammar_targets", []):
            key = item.get("id") or item.get("concept")
            score = _clamp_score(item.get("mastery_score", 0.0))
            successes = max(0, int(item.get("unprompted_successes", 0)))
            graduated = score >= 0.85 and successes >= 3
            status = "mastered" if graduated else "active"
            next_review = (
                (now + timedelta(days=14)).strftime("%Y-%m-%dT%H:%M:%SZ")
                if graduated
                else (now + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
            )
            reconciled_grammar.append(
                {
                    "id": item["id"],
                    "concept": item["concept"],
                    "category": item["category"],
                    "mastery_score": score,
                    "exposures": existing_exposures.get(key, 0) + 1,
                    "unprompted_successes": successes,
                    "last_example_error": item.get("last_example_error", ""),
                    "stealth_drill_strategy": item["stealth_drill_strategy"],
                    "status": status,
                    "next_review_utc": next_review,
                }
            )

        reconciled_vocab: list[dict[str, Any]] = []
        for v in result.get("updated_vocab_targets", []):
            hours = max(1, int(v.get("review_in_hours", 24)))
            next_review = (now + timedelta(hours=hours)).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )
            reconciled_vocab.append(
                {
                    "word": v["word"],
                    "meaning": v["meaning"],
                    "source_context": v.get("source_context", ""),
                    "mastery_score": _clamp_score(v.get("mastery_score", 0.0)),
                    "next_review_utc": next_review,
                }
            )

        await self.memory.save_weakness_graph(
            user_id,
            {
                "grammar_targets": reconciled_grammar,
                "vocab_targets": reconciled_vocab,
            },
        )

        new_playbook = (result.get("updated_teaching_playbook_md") or "").strip()
        if new_playbook:
            await self.memory.save_playbook(user_id, new_playbook)

        cefr_adj = result.get("estimated_cefr_adjustment", "no_change")
        if cefr_adj and cefr_adj != "no_change":
            profile["estimated_cefr"] = cefr_adj
        profile["session_count"] = int(profile.get("session_count", 0)) + 1
        profile["last_active_utc"] = utc_now_iso()
        await self.memory.save_learner_profile(user_id, profile)

        await self.memory.update_user_state(
            user_id,
            turns_since_reflection=0,
            last_reflection_utc=utc_now_iso(),
        )
        logger.info("Reflection completed for user %s", user_id)
        return result
