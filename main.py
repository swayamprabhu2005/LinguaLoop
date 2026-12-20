from __future__ import annotations

import asyncio
import logging
import signal

from adapters.telegram_adapter import TelegramAdapter
from config import get_settings
from core.llm_client import LLMClient
from core.memory_store import MemoryStore
from core.scheduler import ProactiveScheduler
from core.self_learner import SelfLearner
from core.tutor_agent import TutorAgent

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("lingualoop")


async def run_bot() -> None:
    """Initialize all LinguaLoop components and run Telegram polling + scheduler."""
    settings = get_settings()
    if not settings.telegram_bot_token:
        raise RuntimeError(
            "TELEGRAM_BOT_TOKEN is missing. Set it in your .env file."
        )
    if not settings.gemini_api_key:
        raise RuntimeError(
            "GEMINI_API_KEY is missing. Set it in your .env file."
        )

    memory = MemoryStore(
        data_dir=settings.data_dir,
        prompts_dir=settings.prompts_dir,
        database_url=settings.database_url,
    )
    await memory.init()

    llm = LLMClient(api_key=settings.gemini_api_key, model=settings.gemini_model)
    self_learner = SelfLearner(
        memory=memory, llm=llm, prompts_dir=settings.prompts_dir
    )
    tutor = TutorAgent(
        settings=settings, memory=memory, llm=llm, self_learner=self_learner
    )
    adapter = TelegramAdapter(
        settings=settings, memory=memory, tutor=tutor, self_learner=self_learner
    )
    scheduler = ProactiveScheduler(
        settings=settings,
        memory=memory,
        llm=llm,
        send_callback=adapter.send_message,
    )

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    await adapter.start()
    scheduler.start()
    logger.info("LinguaLoop is live on Telegram. Press Ctrl+C to stop.")

    try:
        await stop_event.wait()
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        await scheduler.stop()
        await adapter.stop()
        await memory.close()


def main() -> None:
    try:
        asyncio.run(run_bot())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
