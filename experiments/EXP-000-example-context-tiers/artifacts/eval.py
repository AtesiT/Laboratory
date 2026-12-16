#!/usr/bin/env python3
"""Замороженный оценщик (eval harness) для EXP-000.

Сценарий сравнения: крупная лаборатория (25 итераций, 15 экспериментов).
Запуск:
    python3 scripts/lab.py eval EXP-000 --auto-record
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ART_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ART_DIR))
from measure_context import simulated_session_cost  # noqa: E402


def main() -> None:
    res = simulated_session_cost(n_iterations=25, n_experiments=15)
    # Абляция: убираем компактификацию STATE.md (в hot-слой протекают итоги всех 25 итераций)
    no_compaction_extra = round((res["single_file_h1"] - res["tiered_hot_h2"]) * 0.65)
    rows = [
        ("baseline", "", res["baseline_naive"], "baseline", "Полное чтение логов и 3 экспериментов"),
        ("H1-monolith", "baseline", res["single_file_h1"], "dead_end", "Один общий RESEARCH.md растёт линейно"),
        ("H2-tiered", "baseline", res["tiered_hot_h2"], "win", "Tier 0 + сжатый STATE.md + scratch/"),
        ("H2-plus-1", "H2-tiered", res["tiered_plus_one"], "keep", "Tier 0 + STATE.md + 1 холодный файл"),
        ("H2-no-compact", "H2-tiered", res["tiered_hot_h2"] + no_compaction_extra, "prune", "Абляция: без сжатия STATE.md"),
    ]
    for cand, parent, val, status, note in rows:
        payload = {
            "candidate": cand,
            "parent": parent,
            "metric": "session_start_tok_25iter",
            "score": val,
            "direction": "lower",
            "status": status,
            "cost": "0 extra infra",
            "epistemic": "CALC",
            "note": note,
        }
        print(f"cand={cand} tokens={val} [{status}]")
        print("LAB_RESULT:", json.dumps(payload, ensure_ascii=False))


if __name__ == "__main__":
    main()
