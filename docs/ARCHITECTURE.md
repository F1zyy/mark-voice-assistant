# Architecture

## Thin client / thick brain

```
[Phone mic + wake word] --WebSocket ws://100.94.240.85:8765/?token=...--> [PC brain]
[Phone speaker + actions] <-- JSON answer / WAV / action --              [PC brain]
```

- **Phone** handles: wake word «Марк», audio capture/streaming, playing Piper WAV, executing `phone_*` actions (open apps/settings, media, volume, alarm, flashlight, notifications, navigation), screen-off detection, delayed actions after unlock, auto-reconnect.
- **PC** handles: ASR, intent routing, LLM, dialog memory, notes/reminders/calendar, TTS synthesis, action planning.

## PC components

| File | Role |
|---|---|
| `mark_server.py` | WebSocket server, request pipeline, tool execution, logging |
| `mark_daemon.py` | Desktop microphone daemon, tray icon, llama.cpp autostart, `strip_wake` |
| `jarvis_core.py` | `Brain` (Qwen via OpenAI-compatible API), `Transcriber` (Whisper), `Speaker` (Piper) |
| `fast_router.py` | Layer 1: regex/templates, ~0 ms |
| `encoder_router.py` | Layer 2: multilingual MiniLM embeddings, ~0.02 s |
| `router_learn.py` | Layer 3: learned rules proposed by Qwen, ~0 ms |
| `dialog_memory.py` | Short dialog context (3–4 turns), pending question |
| `skills.py` | Tool registry and executors |
| `notes.py`, `reminders.py`, `calendar_events.py` | Memory / reminders / `.ics` |
| `request_log.py` | Unified `requests.log` |

## Request pipeline (`handle_text`)

1. `strip_wake`, strip stray leading «к» for `ASR-PHONE`.
2. `FAST` — template routes (music, navigation, «открой …», bare app name).
3. `LEARNED` — exact/alias matches from `router_rules.json`.
4. `EMB` — embedding router; guarded: open-verb commands can only yield `phone_open_app` / `phone_open_settings`.
5. `CLARIFY` — if a tool failed with «не нашёл/уточните/отклонено».
6. `QWEN` — tool-calling LLM; on success with FAST+EMB miss schedules background learning.
7. Textual fallbacks, final answer, Piper WAV, `phone_action`.

`awaiting_reply` is sent when the answer is a clarification or a pending question exists. Phone keeps a 10 s follow-up window and returns to `TALK` mode even if the answer arrived late.

## Models

- Qwen3-4B-Q4_K_M (`models/`) served by `llama/llama-server.exe` on `127.0.0.1:1234` (Vulkan, 8192 ctx by default; 4096/1 in `low_memory`).
- Whisper `small`, CPU int8.
- Piper voice `models/voices/ru_RU-dmitri-medium.onnx`.
- Phone wake model: `sherpa-stream-ru2` assets bundled in APK.
- Embedding model: `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` via fastembed.

## Logs

- `mark_server.log` — server events, routes, latencies, connections.
- `requests.log` — one line per request: source, transcript, route, tool, answer, time.
- `llama.log`, `mark.log` — model server and desktop daemon.
