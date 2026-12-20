from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone


@dataclass(slots=True)
class IncomingMessage:
    """Channel-agnostic normalized incoming message."""

    channel: str
    user_id: str
    modality: str  # "text" | "voice" | "image"
    text: str = ""
    media_bytes: bytes | None = None
    mime_type: str = ""
    timestamp_utc: datetime = field(
        default_factory=lambda: datetime.now(timezone.utc)
    )


class ChannelAdapter(ABC):
    """Abstract interface for messaging channel adapters."""

    @abstractmethod
    async def send_message(self, user_id: str, text: str) -> None:
        """Send a text message to a user."""

    @abstractmethod
    async def start(self) -> None:
        """Start receiving messages."""

    @abstractmethod
    async def stop(self) -> None:
        """Gracefully stop the adapter."""
