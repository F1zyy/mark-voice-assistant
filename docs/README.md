# Документация проекта «Марк»

Голосовой помощник с «мозгом» на Windows-ПК и тонким клиентом на Android.

## Порядок чтения для нового агента

1. **HANDOFF.md** — текущее состояние, что сделано, что НЕ лежит в git, ограничения.
2. **ARCHITECTURE.md** — компоненты и поток запроса.
3. **SETUP.md** — как поднять PC-часть и пересобрать Android-приложение.
4. **CONFIGURATION.md** — настройки `config.json` и ротация токена.
5. **ROUTING_AND_LEARNING.md** — FAST / EMB / Qwen / LEARNED и окно ответа.
6. **REMOTE_ACCESS.md** — Tailscale, файрвол, второй телефон, пакет для Telegram.
7. **TROUBLESHOOTING.md** — известные поломки и быстрые фиксы.
8. **MAINTENANCE.md** — rebuild/install/git/push, временные инструменты сборки.

## Коротко

- PC: `mark_server.py` (WebSocket `0.0.0.0:8765`), `mark_daemon.py` (wake word + трей), `jarvis_core.py` (Whisper/Qwen/Piper).
- Phone: `android/MarkPhone` (Kotlin), wake word «Марк», foreground-сервисы, действия на телефоне.
- Удалённо: Tailscale, PC `100.94.240.85`, основной телефон `100.116.134.55`.
- Токен доступа: только в локальном `config.json` (файл в `.gitignore`). **Не публиковать в репозитории и документации.**

Все файлы ниже хранятся в `jarvis/docs` и версионируются в git.
