"""Source checkout entry point: python -m mark <command> [options]."""
import argparse
import runpy
import sys

COMMANDS = {
    "desktop": ("mark.desktop.daemon", "Windows-трей и голосовой цикл"),
    "phone": ("mark.phone.server", "сервер для Android"),
    "core": ("mark.core", "ручная диагностика распознавания и озвучки"),
    "brain": ("mark.model_server", "локальный сервер модели"),
    "download-models": ("tools.setup.download_models", "проверка и подготовка моделей"),
}


def main() -> None:
    parser = argparse.ArgumentParser(description="Марк: голосовой помощник")
    sub = parser.add_subparsers(dest="command", required=True, metavar="команда")
    for key, (_, description) in COMMANDS.items():
        sub.add_parser(key, help=description, add_help=key in {"phone", "brain"})
    options, rest = parser.parse_known_args()
    module, _ = COMMANDS[options.command]
    if rest and options.command in {"phone", "brain"}:
        parser.error("неожиданные параметры: " + " ".join(rest))
    sys.argv[1:] = rest
    runpy.run_module(module, run_name="__main__", alter_sys=True)


if __name__ == "__main__":
    main()
