#!/usr/bin/env python3
"""Замороженный оценщик (eval harness) для EXP-001 — Синдром Шегрена: проектирование лекарства.

ЗАМОРОЖЕНО ДО ПЕРВОГО ПРОГОНА (2026-12-16). Правило честной эволюции:
НЕ подправлять веса/ворота/формулу под кандидатов. Оценки кандидатов —
предрегистрированные экспертные баллы [HYP] в artifacts/candidates.json;
их нельзя менять после первого прогона (только добавлять новых кандидатов).

Команда запуска с авто-записью в scoreboard.jsonl и логом в scratch/:
    python3 scripts/lab.py eval EXP-001 --auto-record
Какой кандидат оценивается — задаётся artifacts/active.txt (список id через запятую).

Рубрика (7 критериев, баллы 0–10) x ворота (мультипликаторы):
    score = 10 * SUM(w_i * s_i/10) * G1 * G2 * G3
  1 target  (w=0.15) — валидация мишени в патогенезе SjD
  2 need    (w=0.20) — закрытие симптомного разрыва (ESSPRI) и функции желёз
  3 diff    (w=0.15) — дифференциация от одобренного и пайплайна (anti-me-too)
  4 safe    (w=0.15) — безопасность хронического применения
  5 feas    (w=0.10) — осуществимость: доставка, CMC, дешёвый доклин-тест
  6 strat   (w=0.10) — стратификация пациентов и биомаркеры
  7 pos     (w=0.15) — вероятность успеха на заявленном уровне (техн.+клинич.)
  G1 (0.75|0.9|1.0)  — прямость адреса симптомного разрыва (нет/частично/напрямую)
  G2 (0.8|0.9|1.0)   — хроническая безопасность (системный иммунопресс/частично/локально)
  G3 (0.85|0.9|1.0)  — disease-modifying потенциал (нет/частично/да)

Формат машинного результата:
    LAB_RESULT: {"candidate": ..., "metric": "score", "score": ..., "direction": "higher",
                 "status": baseline|win|keep|prune, "cost": "...", "epistemic": "CALC",
                 "note": "..."}
"""

from __future__ import annotations

import json
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
CANDIDATES_FILE = HERE / "candidates.json"
ACTIVE_FILE = HERE / "active.txt"
SCOREBOARD_FILE = HERE.parent / "scoreboard.jsonl"

# --- ЗАМОРОЖЕННЫЕ веса критериев (сумма обязана быть 1.0) ---
WEIGHTS: dict[str, float] = {
    "target": 0.15,
    "need": 0.20,
    "diff": 0.15,
    "safe": 0.15,
    "feas": 0.10,
    "strat": 0.10,
    "pos": 0.15,
}
GATE_KEYS = ("g1", "g2", "g3")
GATE_RANGE = (0.70, 1.00)
SCORE_RANGE = (0.0, 10.0)


def validate() -> None:
    total = round(sum(WEIGHTS.values()), 6)
    assert total == 1.0, f"веса должны суммироваться в 1.0, получено {total}"
    lo, hi = GATE_RANGE
    assert lo <= 1.0 <= hi


def load_candidates() -> dict[str, dict]:
    data = json.loads(CANDIDATES_FILE.read_text(encoding="utf-8"))
    for cid, c in data.items():
        scores = c["scores"]
        for k in WEIGHTS:
            assert k in scores, f"{cid}: нет критерия {k}"
            lo, hi = SCORE_RANGE
            assert lo <= float(scores[k]) <= hi, f"{cid}.{k} вне [0,10]"
        for k in GATE_KEYS:
            lo, hi = GATE_RANGE
            assert lo <= float(c["gates"][k]) <= hi, f"{cid}.gates.{k} вне {GATE_RANGE}"
        assert round(sum(c["gates"].values()) / 3, 6) <= 1.0, f"{cid}: gates>1"
    return data


def score_candidate(c: dict) -> float:
    raw = sum(WEIGHTS[k] * (float(c["scores"][k]) / 10.0) for k in WEIGHTS)
    gated = raw
    for k in GATE_KEYS:
        gated *= float(c["gates"][k])
    return round(10.0 * gated, 2)


def current_champion_from_scoreboard() -> float | None:
    """Лучший score до этого прогона (status win/keep/baseline)."""
    if not SCOREBOARD_FILE.exists():
        return None
    best: float | None = None
    for line in SCOREBOARD_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if rec.get("status") in ("prune", "dead_end"):
            continue
        s = float(rec.get("score", 0.0))
        best = s if best is None else max(best, s)
    return best


def main() -> None:
    t0 = time.perf_counter()
    validate()
    all_cands = load_candidates()
    assert "baseline" in all_cands, "в реестре обязан быть baseline"

    if ACTIVE_FILE.exists():
        active = [x.strip() for x in ACTIVE_FILE.read_text(encoding="utf-8").split(",") if x.strip()]
    else:
        active = list(all_cands)
    for cid in active:
        assert cid in all_cands, f"active.txt ссылается на неизвестного кандидата {cid}"

    baseline_score = score_candidate(all_cands["baseline"])
    champ = current_champion_from_scoreboard()

    print(f"Eval EXP-001: baseline_score={baseline_score} pre_run_champion={champ} active={active}")
    for cid in active:
        c = all_cands[cid]
        sc = score_candidate(c)
        if cid == "baseline":
            status = "baseline"
        elif champ is None or sc > champ:
            status = "win"
        elif sc >= baseline_score:
            status = "keep"
        else:
            status = "prune"
        if status == "win":
            champ = sc
        result = {
            "candidate": cid,
            "metric": "score",
            "score": sc,
            "direction": "higher",
            "status": status,
            "cost": "0.1s",
            "epistemic": "CALC",
            "note": c["title"][:110],
        }
        print(f"  {cid:8s} score={sc:5.2f} [{status:8s}] {c['title']}")
        print("LAB_RESULT:", json.dumps(result, ensure_ascii=False))

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    print(f"done in {elapsed_ms:.1f}ms")


if __name__ == "__main__":
    main()
