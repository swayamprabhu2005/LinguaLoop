from __future__ import annotations

from contextlib import asynccontextmanager
import logging
from typing import Any, AsyncIterator

from fastapi import FastAPI, Request
from telegram import Update

from adapters.telegram_adapter import TelegramAdapter
from config import get_settings
from core.llm_client import LLMClient
from core.memory_store import MemoryStore
from core.scheduler import ProactiveScheduler
from core.self_learner import SelfLearner
from core.tutor_agent import TutorAgent

logger = logging.getLogger("lingualoop.webhook")

_runtime: dict[str, Any] = {}


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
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
    await adapter.app.initialize()
    await adapter.app.start()

    scheduler = ProactiveScheduler(
        settings=settings,
        memory=memory,
        llm=llm,
        send_callback=adapter.send_message,
    )
    _runtime["adapter"] = adapter
    _runtime["scheduler"] = scheduler
    _runtime["memory"] = memory
    logger.info("LinguaLoop webhook service initialized (postgres=%s).", memory.use_postgres)
    try:
        yield
    finally:
        await adapter.app.stop()
        await adapter.app.shutdown()
        await memory.close()
        _runtime.clear()


app = FastAPI(title="LinguaLoop Telegram Webhook", lifespan=lifespan)


@app.get("/")
@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "lingualoop"}


@app.post("/telegram/webhook")
async def telegram_webhook(request: Request) -> dict[str, bool]:
    adapter: TelegramAdapter = _runtime["adapter"]
    payload = await request.json()
    update = Update.de_json(payload, adapter.app.bot)
    await adapter.app.process_update(update)
    return {"ok": True}


@app.api_route("/cron/nudge", methods=["GET", "POST"])
async def cron_nudge() -> dict[str, int]:
    scheduler: ProactiveScheduler = _runtime["scheduler"]
    sent = await scheduler.run_once()
    return {"nudges_sent": sent}
