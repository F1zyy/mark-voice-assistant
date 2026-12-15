# HANDOFF — состояние на 15.12.2026

## Что сделано

- Локальный «мозг» на ПК: `mark_server.py`, `mark_daemon.py`, Whisper small (CPU int8), Qwen3-4B Q4_K_M через llama.cpp Vulkan, Piper «Дмитрий» с обращением «сэр».
- Android-приложение: wake word «Марк», работу при выключенном экране, отложенное открытие после разблокировки, auto-reconnect, действия (приложения, настройки,.media, громкость, будильник, фонарик, уведомления, навигация, календарь).
- Память диалога (3–4 реплики), заметки, напоминания, `.ics`-календарь, unified log `jarvis/requests.log`.
- Удалённый доступ через Tailscale: ПК и телефон в одном tailnet, доступ с мобильного интернета проверен.
- Самообучающийся слой роутера (`router_learn.py`): Qwen объясняет промах FAST/EMB и сохраняет безопасное правило в `router_rules.json`.
- Follow-up окно: после уточняющего вопроса Марк слушает ответ 10 с без повторного «Марк».

## Текущая среда

- ПК: Windows, i5-11400F / RX 6650 XT / 16 GB (основной «мозг»).
- Дополнительно обсуждался сервер на AMD A8 4c/4t + 24 GB — пригоден только для лёгкого режима без Qwen3-4B (слишком медленно).
- Телефон пользователя: Xiaomi 13, Tailscale IP `100.116.134.55`.
- Другой телефон: realme gt-neo-3t, Tailscale IP `100.79.208.90`, пользователь `danfox0205@`.
- ПК в tailnet: `desktop-e00r38i`, `100.94.240.85`.
- ExitLag должен быть выключен: его фильтр мешает входящим подключениям.

## Git

- Ветка `master`, последний коммит на момент написания: `068751f` и последующие.
- **Remote не настроен** (`git remote -v` пусто). Чтобы выложить на GitHub, нужен URL репозитория и авторизация (personal access token или SSH-ключ). Без этого `git push` невозможен.
- Всё текстовое/код/документация закоммичено. Рабочее дерево чистое.

## Чего НЕТ в git и почему

| Путь | Размер | Причина |
|---|---:|---|
| `models/Qwen3-4B-Q4_K_M.gguf` | ~2,4 ГБ | лимит GitHub на файлы, `.gitignore` |
| `models/voices/` | ~182 МБ | то же |
| `models/sherpa-stream-ru2/`, `models/sherpa-stream-ru/` | ~53 МБ | то же |
| `llama/` | ~106 МБ | бинарники llama.cpp |
| `cloudflared/` | ~53 МБ | бинарник (часть уже закоммичена) |
| `.venv/` | ~504 МБ | виртуальное окружение |
| `share/*.apk` | ~254 МБ | готовые APK, `.gitignore` |
| `android/MarkPhone/app-debug.apk` | ~151 МБ | билд-артефакт, `.gitignore` |
| `config.json` | — | содержит токен, `.gitignore` |
| `*.log`, `router_rules.json`, `phone_apps.txt` | — | рантайм-данные, `.gitignore` |

Если нужно именно в GitHub — использовать Git LFS и отдельно загрузить тяжёлые модели, либо хранить их вне репозитория и документировать скачивание (`download_models.py`).

## Ограничения и ловушки

- UAC/админство в этой сессии ненадёжны: elevated-скрипты запускает пользователь вручную.
- Не выполнять `netsh winsock reset`, `netsh int ip reset` и не отключать IPv6 при установленном ExitLag — можно сломать его драйвер.
- Easy Anti-Cheat защищает `FortniteClient-Win64-Shipping`: приоритет процесса не поднять.
- Настройки Fortnite: `C:\Users\Robert\AppData\Local\FortniteGame\Saved\Config\WindowsClient\GameUserSettings.ini` (НЕ `AppData\Local\Fortnite`), редактировать только при закрытой игре.
- Сетевые твики и ExitLag-скрипты описаны в корневом `AGENTS.md` рабочей папки — не удалять rollback-скрипты.

## Первые шаги нового агента

1. Прочитать `docs/ARCHITECTURE.md`, `docs/CONFIGURATION.md`, `docs/ROUTING_AND_LEARNING.md`.
2. Проверить `tailscale status`, порт 8765, `mark_server.log`.
3. Не трогать `share/*.apk` без явной просьбы — это пакет для отправки; локальный APK пересобирается отдельно (см. MAINTENANCE.md).
4. Перед изменениями сети держать под рукой rollback-скрипты из `AGENTS.md`.
