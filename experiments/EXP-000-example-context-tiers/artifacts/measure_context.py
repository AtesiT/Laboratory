#!/usr/bin/env python3
"""Мини-бенчмарк EXP-000: сравнение стратегий загрузки контекста ИИ-агента.

Запуск из корня репозитория:
    python3 experiments/EXP-000-example-context-tiers/artifacts/measure_context.py
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts"))
from lab import estimate_tokens  # noqa: E402


def simulated_session_cost(n_iterations: int, n_experiments: int) -> dict[str, int]:
    """Сравнивает примерный объём контекста (в est. tok) при возврате в задачу."""
    # Типичные размеры частей (в символах, смешанный русский текст + код)
    agents_md = "Протокол агента. " * 70              # ~1190 симв (~400 tok)
    index_row = "| EXP-001 | active | prototype | code | Тема | Краткий итог | путь |\n"
    index_md = "# INDEX\n" + index_row * n_experiments

    brief_md = "Постановка задачи, метрики, ограничения, допущения. " * 35
    hypotheses_md = "Гипотеза, механизм, критерий провала, риск. " * 45
    results_md = "Сравнение с baseline, таблица прогонов, ограничения. " * 35
    one_log_iter = (
        "## Итерация N\n"
        "Попробовали вариант, проверили граничный случай, получили промежуточный вывод.\n"
        + "Метрика=12.3 мс, память=4.1 МБ, комментарий по профилированию. " * 6
        + "\n"
    )
    full_log = one_log_iter * n_iterations
    raw_dump = "tick=1024 latency_ms=12.34 mem_kb=4096 status=ok payload_hash=abcdef01\n" * (n_iterations * 25)

    # Горячий STATE.md ограничен бюджетом (выжимка + тупики + следующий шаг)
    hot_state = (
        "---\nid: EXP-001\nstatus: active\nphase: prototype\n---\n"
        + "Краткий статус, лучший результат, следующий шаг, список тупиков. " * 22
    )

    # Стратегия 0 (Baseline): читать всё подряд + сырые логи
    baseline_naive = estimate_tokens(
        agents_md + (brief_md + hypotheses_md + results_md + full_log) * min(n_experiments, 3) + raw_dump
    )
    # Стратегия 1 (H1): один общий RESEARCH.md без разделения hot/cold (всё равно растёт с логами)
    single_file = estimate_tokens(agents_md + brief_md + hypotheses_md + results_md + full_log)
    # Стратегия 2 (H2): Tier 0 (AGENTS + INDEX) + Tier 1 (сжатый STATE.md)
    tiered_hot = estimate_tokens(agents_md + index_md + hot_state)
    # Стратегия 3 (H3): Tier 0 + Tier 1 + 1 релевантный файл (например, hypotheses.md)
    tiered_plus_one = estimate_tokens(agents_md + index_md + hot_state + hypotheses_md)

    return {
        "baseline_naive": baseline_naive,
        "single_file_h1": single_file,
        "tiered_hot_h2": tiered_hot,
        "tiered_plus_one": tiered_plus_one,
    }


def main() -> None:
    scenarios = [
        ("Старт (3 итер., 3 эксп.)", 3, 3),
        ("Середина (10 итер., 6 эксп.)", 10, 6),
        ("Крупная лаб. (25 итер., 15 эксп.)", 25, 15),
    ]
    print(f"{'Сценарий':34s} | {'Baseline':>9s} | {'H1 (1 файл)':>11s} | {'H2 (Tier0+1)':>12s} | {'Экономия H2':>11s} | {'H2+1 файл':>10s}")
    print("-" * 100)
    for label, iters, exps in scenarios:
        res = simulated_session_cost(iters, exps)
        saved = math.floor((1 - res["tiered_hot_h2"] / res["baseline_naive"]) * 100)
        print(
            f"{label:34s} | {res['baseline_naive']:>7d} t | {res['single_file_h1']:>9d} t | "
            f"{res['tiered_hot_h2']:>10d} t | {f'-{saved}%':>11s} | {res['tiered_plus_one']:>8d} t"
        )

    # Также замерим фактические файлы самого EXP-000 (согласовано с `lab.py tokens`)
    exp_dir = Path(__file__).resolve().parents[1]
    state_fp = exp_dir / "STATE.md"
    if state_fp.exists():
        t_state = estimate_tokens(state_fp.read_text(encoding="utf-8"))
        r_dir = exp_dir / "reasoning"
        r_files = list(r_dir.glob("*.md")) if r_dir.exists() else []
        t_all = sum(estimate_tokens(p.read_text(encoding="utf-8")) for p in list(exp_dir.glob("*.md")) + r_files)
        real_saved = round((1 - t_state / t_all) * 100) if t_all else 0
        print(f"\nФактический EXP-000: STATE.md={t_state} tok vs Tier 2 (.md + reasoning)={t_all} tok (-{real_saved}%)")


if __name__ == "__main__":
    main()
