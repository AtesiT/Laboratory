#!/usr/bin/env python3
"""Замороженный оценщик (eval harness) для {{ID}} — {{TITLE}}.

Правило честной эволюции: НЕ подправляй критерии оценки под кандидата.
Команда запуска с авто-записью в scoreboard.jsonl и логом в scratch/:
    python3 scripts/lab.py eval {{ID}} --auto-record

Формат машинного результата (одна строка или несколько):
    LAB_RESULT: {"candidate": "baseline", "metric": "score", "score": 1.0,
                 "direction": "higher", "status": "baseline", "cost": "0.1s",
                 "epistemic": "FACT", "note": "описание"}
"""

from __future__ import annotations

import json
import time


def evaluate_candidate() -> dict[str, object]:
    """Замени на реальный воспроизводимый замер baseline / текущего кандидата."""
    t0 = time.perf_counter()
    # TODO: выполни расчёт / бенчмарк / проверку гипотезы
    measured_score = 0.0
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return {
        "candidate": "baseline",
        "parent": "",
        "metric": "score",
        "score": round(measured_score, 4),
        "direction": "higher",  # "lower" для задержки/токенов/ошибки, "higher" для качества/скорости
        "status": "baseline",   # baseline | win | keep | prune | dead_end
        "cost": f"{elapsed_ms:.1f}ms",
        "epistemic": "FACT",
        "note": "Заменить заглушку на реальный замер",
    }


def main() -> None:
    result = evaluate_candidate()
    print(f"Eval {{ID}}: candidate={result['candidate']} {result['metric']}={result['score']} ({result['cost']})")
    print("LAB_RESULT:", json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
