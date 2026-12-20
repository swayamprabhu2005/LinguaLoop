# LinguaLoop

<p align="left">
  <img src="assets/logo.png" alt="LinguaLoop Logo" width="140" />
</p>

**LinguaLoop** is a self-learning AI language tutor and conversation partner that lives directly inside **Telegram** (100% free tier using Telegram Bot API long polling + Google Gemini 2.5 Flash Free Tier + local SQLite/JSON memory).

## Two-Loop Architecture
1. **Loop 1 — Real-Time Conversation & Stealth Drilling (`core/tutor_agent.py`):** Chats naturally in your target language, handles text, `.ogg` voice notes (verbatim transcription with code-switching & hesitation detection), and photos (menus/signs), while subtly steering the conversation toward active grammar/vocab targets.
2. **Loop 2 — Asynchronous Self-Learning Reflector (`core/self_learner.py`):** Runs every 5 user turns (or via `/reflect` / 30-minute session gap) to audit explicit errors and *structural avoidance*, update `weakness_graph.json`, and **rewrite `teaching_playbook.md`**.
3. **Proactive Spaced-Repetition Nudges (`core/scheduler.py`):** Sends natural check-in starters when tracked vocabulary or grammar targets reach their `next_review_utc` timestamp.

## Quickstart (₹0 / \$0 Setup)
1. **Install dependencies:**
   ```bash
   python -m pip install -r requirements.txt
   ```
2. **Configure environment:**
   Copy `.env.example` to `.env` and add your keys:
   - `GEMINI_API_KEY` (from Google AI Studio)
   - `TELEGRAM_BOT_TOKEN` (from `@BotFather`)
3. **Run the bot:**
   ```bash
   python main.py
   ```
4. **Telegram Commands:**
   - `/start` — Onboarding flow (language, CEFR level, native languages, interests)
   - `/reflect` — Manually trigger Loop 2 reflection & playbook update
   - `/stats` — View CEFR level, session count, and mastery progress bars
   - `/brain` — Inspect the agent's current self-written `teaching_playbook.md`

## Running Tests
```bash
pytest -v
```
