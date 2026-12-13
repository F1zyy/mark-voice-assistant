"""Самовосстанавливающийся слой маршрутизации.

Qwen разбирает промах быстрых классификаторов и предлагает небольшое правило.
Правило сохраняется в JSON (никогда не в исходниках и не в config.json) и на
следующий такой же запрос выполняется мгновенно, без вызова модели.

Откат: learning_enabled=false в config.json или удаление router_rules.json.
"""

from __future__ import annotations

import copy
import json
import os
import re
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent

_FILLERS = re.compile(r"\b(пожалуйста|пожалуй|сэр|ну|давай)\b")
_PUNCT = re.compile(r"[.,!?;:()\[\]{}<>«»\"'/_\\|]+")
_WAKE = re.compile(r"\bмарк\b")


def normalize(text: str) -> str:
    """Приводит фразу к устойчивому ключу для сопоставления."""
    value = _WAKE.sub(" ", (text or "").lower())
    value = _PUNCT.sub(" ", value)
    value = _FILLERS.sub(" ", value)
    return re.sub(r"\s+", " ", value).strip()


def _clean_action(value: Any) -> dict | None:
    if not isinstance(value, dict):
        return None
    tool = str(value.get("tool") or "").strip()
    args = value.get("arguments")
    if not tool or not isinstance(args, dict):
        return None
    return {"tool": tool, "arguments": copy.deepcopy(args)}


class RuleStore:
    """Хранилище выученных правил с ограничениями и TTL."""

    def __init__(
        self,
        path: Path,
        allowed_tools: set[str],
        min_hits: int = 1,
        max_rules: int = 200,
        ttl_days: int = 30,
    ) -> None:
        self.path = Path(path)
        self.allowed = set(allowed_tools)
        self.min_hits = max(1, int(min_hits))
        self.max_rules = max(1, int(max_rules))
        self.ttl = max(1, int(ttl_days)) * 86_400
        self.rules: dict[str, dict] = {}
        self.index: dict[str, str] = {}
        self.lock = threading.Lock()
        self.load()

    def load(self) -> None:
        self.rules = {}
        self.index = {}
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for rule in payload.get("rules", []):
            if not isinstance(rule, dict):
                continue
            signature = normalize(str(rule.get("signature") or ""))
            action = _clean_action(rule.get("action"))
            if not signature or not action or action["tool"] not in self.allowed:
                continue
            if time.time() - float(rule.get("created", 0)) > self.ttl:
                continue
            entry = {
                "signature": signature,
                "action": action,
                "answer": str(rule.get("answer") or ""),
                "reason": str(rule.get("reason") or ""),
                "hits": int(rule.get("hits", 1)),
                "created": float(rule.get("created", time.time())),
            }
            self.rules[signature] = entry
            self.index[signature] = signature
            for alias in rule.get("aliases", []) or []:
                alias_key = normalize(str(alias))
                if alias_key:
                    self.index[alias_key] = signature

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": 1, "rules": list(self.rules.values())}
        fd, tmp = tempfile.mkstemp(prefix="router_rules_", suffix=".json", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
            Path(tmp).replace(self.path)
        except OSError:
            Path(tmp).unlink(missing_ok=True)

    def route(self, text: str) -> tuple[dict | None, str | None]:
        key = normalize(text)
        with self.lock:
            signature = self.index.get(key)
            if not signature:
                return None, None
            rule = self.rules.get(signature)
            if not rule:
                return None, None
            if time.time() - rule["created"] > self.ttl:
                self.rules.pop(signature, None)
                self.index = {k: v for k, v in self.index.items() if v != signature}
                self.save()
                return None, None
            rule["hits"] += 1
            return copy.deepcopy(rule["action"]), rule.get("answer") or None

    def add(
        self,
        text: str,
        action: dict,
        answer: str = "",
        reason: str = "",
        aliases: list[str] | None = None,
    ) -> bool:
        clean = _clean_action(action)
        if not clean or clean["tool"] not in self.allowed:
            return False
        signature = normalize(text)
        if not signature:
            return False
        with self.lock:
            existing = self.rules.get(signature)
            if existing:
                existing["action"] = clean
                if answer:
                    existing["answer"] = answer
                if reason:
                    existing["reason"] = reason
                existing["hits"] = max(existing["hits"], self.min_hits)
            else:
                if len(self.rules) >= self.max_rules:
                    oldest = min(self.rules.values(), key=lambda item: item["created"])
                    self.rules.pop(oldest["signature"], None)
                    self.index = {k: v for k, v in self.index.items() if v != oldest["signature"]}
                self.rules[signature] = {
                    "signature": signature,
                    "action": clean,
                    "answer": answer,
                    "reason": reason,
                    "hits": self.min_hits,
                    "created": time.time(),
                }
            self.index[signature] = signature
            for alias in aliases or []:
                alias_key = normalize(str(alias))
                if alias_key:
                    self.index[alias_key] = signature
            self.save()
        return True

    def forget(self, text: str) -> None:
        key = normalize(text)
        with self.lock:
            signature = self.index.get(key)
            if not signature:
                return
            self.rules.pop(signature, None)
            self.index = {k: v for k, v in self.index.items() if v != signature}
            self.save()


_STORE: RuleStore | None = None
_ENABLED = False


def configure(cfg: dict, allowed_tools: set[str], logger: Callable[[str], None] | None = None) -> None:
    """Инициализирует хранилище. Вызывается один раз при старте сервера."""
    global _STORE, _ENABLED
    _ENABLED = bool(cfg.get("learning_enabled", True))
    if not _ENABLED:
        _STORE = None
        return
    path = Path(cfg.get("router_rules_file") or (ROOT / "router_rules.json"))
    _STORE = RuleStore(
        path=path,
        allowed_tools=allowed_tools,
        min_hits=int(cfg.get("learning_min_hits", 1)),
        max_rules=int(cfg.get("learning_max_rules", 200)),
        ttl_days=int(cfg.get("learning_ttl_days", 30)),
    )
    if logger:
        logger(f" Обучение роутера: {len(_STORE.rules)} правил из {path.name}")


def route(text: str) -> tuple[dict | None, str | None]:
    if not _ENABLED or _STORE is None:
        return None, None
    return _STORE.route(text)


def forget(text: str) -> None:
    if _STORE is not None:
        _STORE.forget(text)


_JUDGE_PROMPT = """Ты — диагностика маршрутизатора голосового помощника Марк.
Пользователь сказал: {text}
Быстрый шаблонный классификатор не нашёл подходящего правила.
Эмбеддинг-классификатор: лучший score={best}, второй={second}, порог={threshold}.
Qwen в итоге выбрал инструмент {tool} с аргументами {arguments}.

Объясни кратко, почему оба классификатора не поняли фразу, и предложи безопасное
правило, которое позволит в будущем обработать такую же фразу без вызова модели.

Верни ТОЛЬКО валидный JSON без пояснений вокруг:
{{"reason":"...","signature":"нормализованная фраза","tool":"...","arguments":{{}},"answer":"...","aliases":[],"safe":true}}

Разрешённые инструменты: {allowed}.
Если сомневаешься — выставь safe=false.
"""


def _parse_json(content: str) -> dict | None:
    value = (content or "").strip()
    value = re.sub(r"^```(?:json)?\s*", "", value)
    value = re.sub(r"\s*```$", "", value)
    start = value.find("{")
    end = value.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        parsed = json.loads(value[start : end + 1])
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def consider(
    brain: Any,
    text: str,
    action: dict,
    diagnostics: dict,
    allowed_tools: set[str],
    logger: Callable[[str], None] | None = None,
) -> None:
    """Фоновая диагностика промаха и сохранение безопасного правила."""
    if not _ENABLED or _STORE is None or brain is None:
        return
    clean = _clean_action(action)
    if not clean or clean["tool"] not in allowed_tools:
        return
    try:
        messages = [
            {
                "role": "system",
                "content": "Ты помогаешь маршрутизатору. Отвечай только компактным JSON.",
            },
            {
                "role": "user",
                "content": _JUDGE_PROMPT.format(
                    text=text,
                    best=diagnostics.get("best", 0.0),
                    second=diagnostics.get("second", 0.0),
                    threshold=diagnostics.get("threshold", 0.72),
                    tool=clean["tool"],
                    arguments=json.dumps(clean["arguments"], ensure_ascii=False),
                    allowed=", ".join(sorted(allowed_tools)),
                ),
            },
        ]
        message = brain._post(messages, max_tokens=250)
        data = _parse_json(str(message.get("content") or ""))
        if not data or data.get("safe") is not True:
            if logger:
                logger("Обучение: Qwen не предложил безопасное правило")
            return
        proposed = _clean_action(
            {"tool": data.get("tool") or clean["tool"], "arguments": data.get("arguments") or clean["arguments"]}
        )
        if not proposed or proposed["tool"] not in allowed_tools:
            return
        aliases = data.get("aliases") if isinstance(data.get("aliases"), list) else []
        ok = _STORE.add(
            text=str(data.get("signature") or text),
            action=proposed,
            answer=str(data.get("answer") or ""),
            reason=str(data.get("reason") or ""),
            aliases=[str(item) for item in aliases],
        )
        if logger:
            logger(
                f"Обучение: правило '{normalize(text)}' → {proposed['tool']}"
                if ok
                else "Обучение: правило отклонено"
            )
    except Exception as exc:  # обучение никогда не должно ломать ответ
        if logger:
            logger(f"Обучение: ошибка диагностики: {exc}")


def learn_async(
    brain: Any,
    text: str,
    action: dict,
    diagnostics: dict,
    allowed_tools: set[str],
    logger: Callable[[str], None] | None = None,
) -> None:
    if not _ENABLED or _STORE is None:
        return
    threading.Thread(
        target=consider,
        args=(brain, text, action, diagnostics, allowed_tools, logger),
        daemon=True,
        name="router-learning",
    ).start()
