<div align="center">
  <img src="assets/logo.png" alt="LinguaLoop Logo" width="150" />
  <h1>LinguaLoop</h1>
  <p><strong>A self-learning AI language tutor and conversation partner that lives inside Telegram.</strong></p>
  <p>Two-Loop Architecture · Stealth Drilling · Avoidance Detection · Self-Rewriting Playbook · ₹0 Free Tier</p>
</div>

---

## Overview

**LinguaLoop** replaces static, gamified language lessons with an emotionally intelligent bilingual conversation partner on **Telegram**. It remembers recurring grammar blind spots, detects *avoided* sentence structures and voice-note hesitations, and autonomously rewrites its own teaching strategy (`teaching_playbook.md`) for each learner.

### Key Features
- **Text, Voice Notes & Real-World Artifacts:** Chat via text, send `.ogg` voice notes (transcribed verbatim with code-switching and `[pause]` detection via Gemini 2.5 Flash), or forward photos of menus/signs for instant vocabulary extraction and roleplay.
- **Stealth Drilling:** Naturally steers casual conversations to elicit weak or avoided grammar concepts without feeling like a worksheet.
- **Self-Learning Loop (Loop 2):** Runs asynchronously every 5 user turns (or on `/reflect` / 30-minute session gaps) to audit explicit errors + structural avoidance, update mastery scores in `weakness_graph.json`, and rewrite `teaching_playbook.md`.
- **Proactive Spaced-Repetition Nudges:** Invites natural check-in conversations when tracked vocabulary or grammar targets reach their `next_review_utc` timestamp.
- **Zero-Cost Stack:** Runs on Telegram Bot API + Google Gemini 2.5 Flash Free Tier + Neon Postgres Free Tier (or local SQLite).

---

## Two-Loop Architecture

```text
Telegram (Text / .ogg Voice / Photo)
   │
   ▼
Loop 1: Real-Time Tutor Agent (core/tutor_agent.py)
   ├── Loads learner_profile, weakness_graph, and teaching_playbook.md
   ├── Injects top 1–2 active stealth-drill targets
   └── Replies naturally + optional 1-line micro-correction
   │
   ▼  (Async every 5 turns / /reflect / 30-min gap)
Loop 2: Self-Learning Reflector (core/self_learner.py)
   ├── Audits explicit errors, structural avoidance, and code-switching gaps
   ├── Updates mastery scores (graduating items at >= 0.85 across >= 3 sessions)
   └── Rewrites teaching_playbook.md for future turns
   │
   ▼
Persistent Memory (core/memory_store.py)
   └── Neon Postgres (when DATABASE_URL is set) or Local SQLite + JSON/MD
```

---

## Project Structure

```text
LinguaLoop/
├── main.py                     # Local Telegram long-polling entrypoint
├── webhook.py                  # FastAPI webhook + /cron/nudge entrypoint (for Render)
├── render.yaml                 # Render Blueprint deployment manifest
├── config.py                   # Pydantic settings loaded from .env
├── requirements.txt            # Python dependencies
├── assets/
│   └── logo.png                # Transparent trimmed LinguaLoop logo
├── adapters/
│   ├── base.py                 # Channel-agnostic adapter interface
│   └── telegram_adapter.py     # Telegram commands & text/voice/photo handlers
├── core/
│   ├── llm_client.py           # Google GenAI (Gemini 2.5 Flash) async wrapper
│   ├── memory_store.py         # Dual Neon Postgres / local SQLite memory store
│   ├── tutor_agent.py          # Loop 1 real-time tutor & stealth-drill engine
│   ├── self_learner.py         # Loop 2 reflector & playbook rewriter
│   └── scheduler.py            # Spaced-repetition proactive nudge scheduler
├── prompts/
│   ├── tutor_system.md         # Loop 1 system prompt
│   ├── reflector_system.md     # Loop 2 structured JSON audit prompt
│   ├── initial_playbook.md     # Day 1 seed teaching playbook
│   ├── transcribe_voice.md     # Multimodal audio transcription prompt
│   └── nudge_system.md         # Proactive check-in prompt
└── tests/                      # Automated pytest suite (mocked LLM)
```

---

## Telegram Commands

| Command | Description |
| :--- | :--- |
| `/start` | Run 4-step onboarding (target language, CEFR level, native languages, interests) |
| `/stats` | View CEFR level, session count, and grammar/vocabulary mastery progress bars |
| `/brain` | Inspect the agent's current self-written `teaching_playbook.md` |
| `/reflect` | Manually trigger Loop 2 reflection and update the playbook immediately |

---

## Environment Variables

Copy `.env.example` to `.env` for local runs, or configure these in your cloud host:

| Variable | Required | Default | Description |
| :--- | :--- | :--- | :--- |
| `GEMINI_API_KEY` | Yes | — | Google AI Studio API key (free tier) |
| `TELEGRAM_BOT_TOKEN` | Yes | — | Bot token from `@BotFather` |
| `DATABASE_URL` | Cloud only | `""` | Neon Postgres URL (leave empty for local SQLite) |
| `GEMINI_MODEL` | No | `gemini-2.5-flash` | Gemini model ID |
| `REFLECT_EVERY_N_TURNS` | No | `5` | Turns between automatic Loop 2 reflections |
| `SESSION_GAP_MINUTES` | No | `30` | Inactivity gap that triggers reflection |
| `MAX_DAILY_NUDGES` | No | `1` | Max proactive spaced-repetition nudges per user/day |

---

## Local Quickstart (Long Polling + SQLite)

1. **Install dependencies:**
   ```bash
   python -m pip install -r requirements.txt
   ```
2. **Create `.env`:**
   ```bash
   cp .env.example .env
   ```
   Fill in `GEMINI_API_KEY` and `TELEGRAM_BOT_TOKEN`.
3. **Run the bot:**
   ```bash
   python main.py
   ```

---

## Free Cloud Deployment (Render + Neon Postgres)

1. Create a free Postgres database on [Neon](https://neon.tech) and copy the `DATABASE_URL`.
2. Deploy this repo on [Render](https://dashboard.render.com) using the included [render.yaml](render.yaml) (`uvicorn webhook:app --host 0.0.0.0 --port $PORT`).
3. Add `GEMINI_API_KEY`, `TELEGRAM_BOT_TOKEN`, and `DATABASE_URL` in Render's **Environment** settings.
4. Set the Telegram webhook once in your browser:
   ```text
   https://api.telegram.org/bot<TELEGRAM_BOT_TOKEN>/setWebhook?url=<YOUR_RENDER_URL>/telegram/webhook
   ```

---

## Running Tests

```bash
python -m pytest -v
```
