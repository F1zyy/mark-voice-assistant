# Установка и первый запуск

## Windows

Из корня репозитория в PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements/windows-py312.lock
Copy-Item config.example.json config.json
.\.venv\Scripts\python.exe -m tools.setup.download_models
```

В `config.json` проверьте настройки Whisper, Piper и wake-модели. Загрузчик подготавливает Qwen, Piper, Sherpa и GTCRN. Исполняемый файл llama.cpp устанавливается отдельно; Whisper и эмбеддер заметок могут загрузить свои веса при первом запуске. Для LM Studio или другой совместимой службы укажите URL и модель. Проверка: `python -m mark core --check`. Для запуска есть `start_brain.bat`, `start_mark.bat` и `start_server.bat`.

Сервер по умолчанию слушает только `127.0.0.1`; для мобильного подключения укажите конкретный частный адрес и случайный токен, см. [подключение](REMOTE_ACCESS.md). На Windows разрешайте вход по штатным настройкам для нужной сети. Не переименовывайте интерпретатор для обхода правил.

## Android

Сборка, поля соединения и управление микрофоном описаны в [инструкции Android](../android/MarkPhone/README.md). Работу конкретного телефона и аудиоустройств проверяйте отдельно от офлайн-тестов.
