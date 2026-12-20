from __future__ import annotations

import json
from typing import Any

from google import genai
from google.genai import types


class LLMClient:
    """Thin async wrapper around the Google GenAI SDK (Gemini 2.5 Flash)."""

    def __init__(self, api_key: str, model: str = "gemini-2.5-flash") -> None:
        self.model = model
        self._client = genai.Client(api_key=api_key) if api_key else None

    def _require_client(self) -> genai.Client:
        if self._client is None:
            raise RuntimeError(
                "GEMINI_API_KEY is not configured. Add it to your .env file."
            )
        return self._client

    async def generate_text(
        self,
        system_instruction: str,
        user_message: str,
        history: list[dict[str, str]] | None = None,
    ) -> str:
        """Generate a conversational reply with optional prior turn history."""
        client = self._require_client()
        contents: list[types.Content] = []
        for msg in history or []:
            role = "model" if msg.get("role") == "assistant" else "user"
            contents.append(
                types.Content(
                    role=role,
                    parts=[types.Part.from_text(text=msg["content"])],
                )
            )
        contents.append(
            types.Content(
                role="user",
                parts=[types.Part.from_text(text=user_message)],
            )
        )
        response = await client.aio.models.generate_content(
            model=self.model,
            contents=contents,
            config=types.GenerateContentConfig(
                system_instruction=system_instruction,
                temperature=0.7,
            ),
        )
        return (response.text or "").strip()

    async def transcribe_audio(
        self, audio_bytes: bytes, mime_type: str, prompt: str
    ) -> str:
        """Transcribe a voice note verbatim using Gemini multimodal audio."""
        client = self._require_client()
        response = await client.aio.models.generate_content(
            model=self.model,
            contents=[
                types.Part.from_bytes(data=audio_bytes, mime_type=mime_type),
                types.Part.from_text(text=prompt),
            ],
            config=types.GenerateContentConfig(temperature=0.1),
        )
        return (response.text or "").strip()

    async def analyze_image(
        self, image_bytes: bytes, mime_type: str, prompt: str
    ) -> str:
        """Analyze a real-world artifact image (menu, sign, etc.) for vocab & roleplay."""
        client = self._require_client()
        response = await client.aio.models.generate_content(
            model=self.model,
            contents=[
                types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
                types.Part.from_text(text=prompt),
            ],
            config=types.GenerateContentConfig(temperature=0.5),
        )
        return (response.text or "").strip()

    async def generate_structured_json(
        self,
        system_instruction: str,
        user_prompt: str,
        response_schema: dict[str, Any],
    ) -> dict[str, Any]:
        """Run a structured JSON generation call enforced by Gemini response_schema."""
        client = self._require_client()
        response = await client.aio.models.generate_content(
            model=self.model,
            contents=user_prompt,
            config=types.GenerateContentConfig(
                system_instruction=system_instruction,
                response_mime_type="application/json",
                response_schema=response_schema,
                temperature=0.2,
            ),
        )
        raw = (response.text or "{}").strip()
        return json.loads(raw)
