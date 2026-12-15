# Проверка Марка

## Автотесты без устройств

Запускайте из корня проекта в отдельном окружении Python 3.12. Интернет
нужен для установки пакетов, но не для самого прогона. Для тестов не нужны
`config.json`, токены, телефон, микрофон, модели, ADB или запущенный сервер.

Windows, PowerShell:

```powershell
py -3.12 -m venv .venv-test
.\.venv-test\Scripts\python.exe -m pip install --only-binary=:all: -r requirements/test.txt
.\.venv-test\Scripts\python.exe -m pip check
.\.venv-test\Scripts\python.exe -m pytest -q
```

Linux:

```sh
python3.12 -m venv .venv-test
.venv-test/bin/python -m pip install --only-binary=:all: -r requirements/test.txt
.venv-test/bin/python -m pip check
.venv-test/bin/python -m pytest -q
```

По умолчанию pytest собирает каталог `tests/`. Транспорт модели, телефон и
Windows API подменяются там, где реальная операция имела бы побочный эффект.
Фикстура запрещает непредусмотренные HTTP-запросы через requests. Отдельный
тест импортирует корневые диагностические скрипты без сторонних пакетов.
Это не проверка качества реального распознавания, корректности APK на телефоне
или времени отклика Qwen на конкретном ПК.

## Windows и модели

`requirements/runtime.txt` задаёт допустимые версии. `requirements/windows-py312.lock` —
фиксированный набор прямых и транзитивных зависимостей для Windows x64,
CPython 3.12, а не для Android или Linux. См. [установку](SETUP.md).
Для обновления снимка в чистой рабочей копии:

```sh
uv pip compile --python-platform x86_64-pc-windows-msvc --python-version 3.12 --only-binary=:all: --no-annotate --no-header requirements/runtime.txt -o requirements/windows-py312.lock
```

Проверьте разницу версий, затем повторите установку с нуля и `pip check` на
Windows. Разрешение зависимостей не заменяет проверку нативных библиотек.
Для обновления двух или трёх конкретных пакетов предпочтительнее добавить
`--upgrade-package имя` для каждого, чем обновлять все зависимости сразу.

`python -m tools.setup.download_models --check` проверяет наличие, размер и SHA-256
девяти файлов из манифеста без записи и сети. Это Qwen GGUF, голос Piper с
конфигурацией, пять файлов для wake word и GTCRN. Веса Whisper и FastEmbed,
а также llama.cpp в манифест не входят. Обычный запуск загрузчика берёт
совпадающие файлы wake word из Android-ресурсов. Остальные файлы загружаются
с закреплённых ревизий Hugging Face. Неполная загрузка не заменяет модель.
Если нужны именно стандартные версии, сначала сохраните свои модификации за
пределами каталога моделей, затем используйте `--repair` для замены отличающихся
файлов. Проверка не выполняется при каждом запуске Марка.

## Ручные пробы

Модули в `tools/diagnostics/` — это сценарии диагностики, не автоматические тесты.
Скрипты голоса, wake word и шумоподавления требуют локальных моделей или
записей. `python -m tools.diagnostics.voice` создаёт WAV, `python -m tools.diagnostics.wake` читает его.
Отсутствие модели не считается успешным распознаванием.

Для сетевых проб нужен **отдельный тестовый сервер**. Запуск с `--live`
действительно отправляет команды: не применяйте их к рабочему экземпляру.

- `python -m tools.diagnostics.server_client --live`: отправить текст, сохранить полученный WAV.
- `python -m tools.diagnostics.server_audio --live`: отправить запись из `.mark-data/diagnostics/test_voice.wav` (или прежней `models/test_voice.wav`)
  в виде одноканального PCM, 16 кГц.
- `python -m tools.diagnostics.followup_payload --live`: проверить уточняющий вопрос и ответ.

Локальные пробы используют только 127.0.0.1 и читают порт и токен из
`config.json`. Они могут передать тестовый список приложений из `phone_apps.txt`.
Для `python -m tools.diagnostics.remote_tunnel --live` задайте в окружении отдельный тестовый
`MARK_TEST_URL` (только `wss://`, без параметров) и `MARK_TEST_TOKEN`.
Эта проверка не отправляет местный список приложений. Токен передаётся в
заголовке Authorization, а не в URL. Не включайте отладочное логирование
WebSocket-заголовков и не публикуйте конфигурацию или записи.
