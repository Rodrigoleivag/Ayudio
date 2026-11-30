"""Channel-independent message model."""

from dataclasses import dataclass, field
from typing import Literal


@dataclass
class ChannelContext:
    """Resolved tenant + channel credentials for one inbound webhook."""

    channel: Literal["whatsapp", "telegram"]
    company_id: str
    company_slug: str
    company_name: str
    credentials: dict
    external_id: str | None = None  # WhatsApp phone_number_id / Telegram bot username
    voice_replies_enabled: bool = True


@dataclass
class InboundMessage:
    channel: Literal["whatsapp", "telegram"]
    message_id: str
    user_id: str  # WhatsApp wa_id / Telegram user id
    chat_id: str  # where to reply (WhatsApp: wa_id, Telegram: chat id)
    text: str | None = None
    button_id: str | None = None  # payload of a pressed button / list row / callback
    audio_ref: str | None = None  # WhatsApp media id / Telegram file_id
    display_name: str | None = None
    unsupported: str | None = None  # e.g. "image"
    callback_query_id: str | None = None


@dataclass
class Button:
    id: str  # <= 64 bytes (Telegram callback_data limit)
    title: str


@dataclass
class OutboundMessage:
    text: str = ""
    buttons: list[Button] = field(default_factory=list)
    list_title: str = "Ver opciones"  # WhatsApp list button label when > 3 options
    audio_ogg: bytes | None = None
