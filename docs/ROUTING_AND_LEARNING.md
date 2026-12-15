# Routing and self-learning

## Order of layers

`FAST → BARE → LEARNED → EMB → CLARIFY/QWEN → fallbacks`

- **FAST** (`fast_router.py`): regex/templates for music, navigation, «открой <name>», bare app names. ~0 ms.
- **BARE**: fuzzy app-name resolution via `resolve_phone_app()`.
- **LEARNED** (`router_learn.py`): exact normalized phrase (or alias) → stored action. ~0 ms.
- **EMB** (`encoder_router.py`): MiniLM embeddings, threshold `0.72`, margin `0.08`.
- **QWEN**: tool-calling LLM; slow path, also the source of new rules.

### EMB guard

If the text contains an open/verb (`открой`, `запусти`, `открыть`, …), EMB is only allowed to return `phone_open_app` or `phone_open_settings`. This prevents false matches like «открой бролстос» → `phone_volume`.

## How learning works

1. Trigger: the request reached Qwen (`route_label == "QWEN"`) and Qwen successfully produced a `phone_*` action, while FAST and EMB both missed.
2. A background thread calls `router_learn.consider()` with diagnostics (text, best/second embedding scores, reason, chosen action).
3. Qwen is asked (temperature ≈ 0, ≤250 tokens) for strict JSON:
   ```json
   {
     "reason": "...",
     "signature": "нормализованная фраза",
     "tool": "phone_open_app",
     "arguments": {},
     "answer": "...",
     "aliases": [],
     "safe": true
   }
   ```
4. Only `safe: true`, valid JSON, and tools from the `phone_*` whitelist are stored.
5. `router_rules.json` (gitignored) holds rules, hits, timestamps, aliases. On repeat, `LEARNED` logs `LEARNED: phone_open_app (0.00 с)`.
6. If a learned tool later answers «не нашёл», the rule is removed automatically.
7. Rollback: `learning_enabled: false` or delete `router_rules.json`. No source/config auto-editing.

## Clarification and follow-up

- `dialog_memory.set_question()` records pending questions; 3–4 turn memory.
- Server sends `awaiting_reply` when `route_label == CLARIFY` or a question is pending (not based on a literal `?`).
- Phone (`MarkService.kt`) sets a 10 s `followupUntil`, and if the answer arrived after `finishTalk()` had already switched to `WAKE`, it forces `TALK` mode again, resets the recognizer, arms `followupArmed`, and restarts the audio loop. The next utterance is accepted **without** saying «Марк».
- After the window, mode returns to `WAKE`.

## Observed behavior

- «открой бролстос» → alias → `phone_open_app` Brawl Stars (verified with test harness).
- «к открой бролстос» → stray leading «к» from wake ASR is stripped for `ASR-PHONE`.
- Slow Qwen answers no longer lose the follow-up window.
