from __future__ import annotations

import logging
from pathlib import Path

from telegram import Update
from telegram.constants import ChatAction, ParseMode
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from adapters.base import ChannelAdapter
from config import Settings
from core.memory_store import MemoryStore
from core.self_learner import SelfLearner
from core.tutor_agent import TutorAgent

logger = logging.getLogger(__name__)


def _user_id_from_update(update: Update) -> str:
    chat_id = update.effective_chat.id if update.effective_chat else 0
    return f"tg_{chat_id}"


def _progress_bar(score: float, width: int = 10) -> str:
    filled = round(max(0.0, min(1.0, score)) * width)
    return "█" * filled + "░" * (width - filled)


class TelegramAdapter(ChannelAdapter):
    """Phase 1 Free Telegram Bot API adapter using long polling."""

    def __init__(
        self,
        settings: Settings,
        memory: MemoryStore,
        tutor: TutorAgent,
        self_learner: SelfLearner,
    ) -> None:
        self.settings = settings
        self.memory = memory
        self.tutor = tutor
        self.self_learner = self_learner
        self.app: Application = (
            Application.builder().token(settings.telegram_bot_token).build()
        )
        self._register_handlers()

    def _register_handlers(self) -> None:
        self.app.add_handler(CommandHandler("start", self._cmd_start))
        self.app.add_handler(CommandHandler("reflect", self._cmd_reflect))
        self.app.add_handler(CommandHandler("stats", self._cmd_stats))
        self.app.add_handler(CommandHandler("brain", self._cmd_brain))
        self.app.add_handler(
            MessageHandler(filters.TEXT & ~filters.COMMAND, self._on_text)
        )
        self.app.add_handler(MessageHandler(filters.VOICE, self._on_voice))
        self.app.add_handler(MessageHandler(filters.PHOTO, self._on_photo))

    async def _reply(self, update: Update, text: str) -> None:
        if not update.message:
            return
        try:
            await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)
        except Exception:
            await update.message.reply_text(text)

    async def _cmd_start(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        user_id = _user_id_from_update(update)
        logo_path = Path(self.settings.assets_dir) / "logo.png"
        if update.message and logo_path.exists():
            with logo_path.open("rb") as f:
                await update.message.reply_photo(photo=f)
        reply = await self.tutor.start_onboarding(user_id)
        await self._reply(update, reply)

    async def _cmd_reflect(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        user_id = _user_id_from_update(update)
        if not self.memory.is_onboarded(user_id):
            await self._reply(update, "Run `/start` first to set up your profile!")
            return
        if update.effective_chat:
            await context.bot.send_chat_action(
                chat_id=update.effective_chat.id, action=ChatAction.TYPING
            )
        result = await self.self_learner.run_reflection(user_id)
        if not result:
            await self._reply(
                update, "Not enough conversation turns yet to reflect on."
            )
            return
        summary = result.get("session_summary", "Reflection complete.")
        g_count = len(result.get("updated_grammar_targets", []))
        v_count = len(result.get("updated_vocab_targets", []))
        await self._reply(
            update,
            f"🧠 *Self-Learning Reflection Complete*\n\n"
            f"{summary}\n\n"
            f"• Grammar targets tracked: `{g_count}`\n"
            f"• Vocab targets tracked: `{v_count}`\n"
            f"• `teaching_playbook.md` updated! Run `/brain` to inspect it.",
        )

    async def _cmd_stats(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        user_id = _user_id_from_update(update)
        if not self.memory.is_onboarded(user_id):
            await self._reply(update, "Run `/start` first to set up your profile!")
            return
        profile = await self.memory.load_learner_profile(user_id)
        graph = await self.memory.load_weakness_graph(user_id)

        lines = [
            f"📊 *LinguaLoop Stats — {profile.get('target_language', '')}*",
            f"CEFR: `{profile.get('estimated_cefr', 'A2')}` | Sessions: `{profile.get('session_count', 1)}`",
            "",
            "*Grammar & Avoidance Targets:*",
        ]
        grammar = graph.get("grammar_targets", [])
        if not grammar:
            lines.append("_None tracked yet—keep chatting!_")
        for g in grammar[:6]:
            score = float(g.get("mastery_score", 0.0))
            badge = "✅" if g.get("status") == "mastered" else "🎯"
            lines.append(
                f"{badge} `{_progress_bar(score)}` {int(score * 100)}% — {g.get('concept')}"
            )

        vocab = graph.get("vocab_targets", [])
        if vocab:
            lines.append("")
            lines.append("*Vocabulary Targets:*")
            for v in vocab[:6]:
                score = float(v.get("mastery_score", 0.0))
                lines.append(
                    f"• `{_progress_bar(score)}` {int(score * 100)}% — *{v.get('word')}* ({v.get('meaning')})"
                )

        await self._reply(update, "\n".join(lines))

    async def _cmd_brain(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        user_id = _user_id_from_update(update)
        if not self.memory.is_onboarded(user_id):
            await self._reply(update, "Run `/start` first to set up your profile!")
            return
        playbook = await self.memory.load_playbook(user_id)
        await self._reply(
            update, f"🧠 *Current Self-Written Teaching Playbook*\n\n{playbook}"
        )

    async def _on_text(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        if not update.message or not update.message.text:
            return
        user_id = _user_id_from_update(update)
        if update.effective_chat:
            await context.bot.send_chat_action(
                chat_id=update.effective_chat.id, action=ChatAction.TYPING
            )
        reply = await self.tutor.handle_text(user_id, update.message.text)
        await self._reply(update, reply)

    async def _on_voice(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        if not update.message or not update.message.voice:
            return
        user_id = _user_id_from_update(update)
        if update.effective_chat:
            await context.bot.send_chat_action(
                chat_id=update.effective_chat.id, action=ChatAction.TYPING
            )
        tg_file = await context.bot.get_file(update.message.voice.file_id)
        audio_buf = await tg_file.download_as_bytearray()
        reply = await self.tutor.handle_voice(
            user_id, bytes(audio_buf), mime_type="audio/ogg"
        )
        await self._reply(update, reply)

    async def _on_photo(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        if not update.message or not update.message.photo:
            return
        user_id = _user_id_from_update(update)
        if update.effective_chat:
            await context.bot.send_chat_action(
                chat_id=update.effective_chat.id, action=ChatAction.TYPING
            )
        largest = update.message.photo[-1]
        tg_file = await context.bot.get_file(largest.file_id)
        img_buf = await tg_file.download_as_bytearray()
        reply = await self.tutor.handle_image(
            user_id,
            bytes(img_buf),
            mime_type="image/jpeg",
            caption=update.message.caption or "",
        )
        await self._reply(update, reply)

    async def send_message(self, user_id: str, text: str) -> None:
        chat_id = int(str(user_id).removeprefix("tg_"))
        try:
            await self.app.bot.send_message(
                chat_id=chat_id, text=text, parse_mode=ParseMode.MARKDOWN
            )
        except Exception:
            await self.app.bot.send_message(chat_id=chat_id, text=text)

    async def start(self) -> None:
        await self.app.initialize()
        await self.app.start()
        if self.app.updater is not None:
            await self.app.updater.start_polling(drop_pending_updates=True)
        logger.info("TelegramAdapter polling started.")

    async def stop(self) -> None:
        if self.app.updater is not None and self.app.updater.running:
            await self.app.updater.stop()
        await self.app.stop()
        await self.app.shutdown()
        logger.info("TelegramAdapter stopped.")
