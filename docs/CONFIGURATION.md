# Configuration

`config.json` is the live configuration and is **gitignored** because it contains the access token. Use `config.example.json` as the tracked template.

## Key groups

### Server / access

| Key | Meaning |
|---|---|
| `server_host` | Bind address, `0.0.0.0` |
| `server_port` | `8765` |
| `server_token` | Secret token required by the phone in the WebSocket query string |
| `lm_studio_url` | OpenAI-compatible llama.cpp endpoint, `http://127.0.0.1:1234/v1` |
| `request_timeout` | LLM timeout, seconds |
| `enable_thinking` | `false` for Qwen3 (faster) |

### Models / audio

`whisper_model`, `whisper_device`, `whisper_compute_type`, `wake_word`, `wake_model`, `wake_threshold`, `piper_model`, `piper_length_scale`, `sample_rate`, `record_max_seconds`, `speech_title`, `append_title`.

### Behavior

`memory_enabled`, `skills_enabled`, `stream_answers`, `warmup`, `low_memory`, `language`, `search_folders`, `calendar_dir`, `notes_dir`.

### Router learning (added 13.12.2026)

| Key | Default | Meaning |
|---|---:|---|
| `learning_enabled` | `true` | Master switch; `false` restores old behavior |
| `router_rules_file` | `""` | Empty = `jarvis\router_rules.json` |
| `learning_min_hits` | `1` | Initial hit count for a new rule |
| `learning_max_rules` | `200` | Cap |
| `learning_ttl_days` | `30` | Expire unused rules |

## Token rotation

1. Generate a random string (the current one is 43 chars, URL-safe base64 style).
2. Set `server_token` in `config.json`.
3. Restart `mark_server.py` / `start_server.bat`.
4. Update the phone: open Settings in Mark and re-enter the token, or relaunch with `--es token <NEW>`.
5. Repeat on every phone. Never commit `config.json`.

## Aliases

`app_aliases` maps ASR mishearings to app labels, e.g. `бролстос`, `бравлстас`, `brawl stars` → `Brawl Stars`. Several aliases are also hardcoded in `mark_server.py::APP_ALIASES` so basic typo tolerance survives a fresh `config.json` without the file.

## Network prerequisites

Inbound TCP 8765 must be allowed. The elevated helper creates rule `Mark Server 8765` (Allow, Any profile). Windows had Block rules for `python.exe`/`pythonw.exe`; they were disabled and `NotifyOnListen=False` was set for the Private profile. Tailscale adapter category is Public.
