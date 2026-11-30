# bot-service

Multi-tenant messaging gateway + AI assistant.

| Module | |
|---|---|
| `bot/main.py` | Webhooks: `GET/POST /webhooks/whatsapp`, `POST /webhooks/telegram/{company_slug}`, `POST /internal/send` (human replies) |
| `bot/channels/` | WhatsApp Cloud API and Telegram adapters (parse, verify, send, media download) |
| `bot/engine/` | conversation engine, LLM agent loop, tools, prompts, deterministic summaries |
| `bot/voice/` | STT (faster-whisper / OpenAI-compatible), TTS (Piper / OpenAI-compatible), ffmpeg helpers |
| `bot/state.py` | Redis (or in-memory) conversation state, locks, dedup, rate limits |

LLM: NVIDIA NIM through its OpenAI-compatible API (`LLM_PROVIDER=nim`, `LLM_MODEL` must support tool calling).
With `LLM_PROVIDER=mock` the bot runs in deterministic menu mode.

```bash
pip install -r requirements-dev.txt && pytest
uvicorn bot.main:app --reload --port 8000
```
