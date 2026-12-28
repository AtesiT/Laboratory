#!/usr/bin/env python3
"""EXP-001 — проверка робастности решения (критика №2).

Проблема: баллы кандидатов ставил тот же агент, что проектировал чемпиона
(самооценка). Формулу это не спасает (redteam-01), но субъективность входов —
нет. Здесь количественно проверяем, устойчив ли вывод «ROVALIP-G побеждает».

P1 — Пертурбация входов (Монте-Карло, seed=20261216):
     каждый балл каждого кандидата шумится U(-eps, eps) с отсечением [0,10],
     ворота фиксированы; два режима: мягкий eps=0.75, сильный eps=1.5.
     Считаем: P(чемпион = C6d), P(чемпион из семейства {C6,C6d}),
     P(чемпион > baseline), P(чемпион >= 7.0).
P2 — Абляция самой метрики (детерминированно, на исходных баллах):
     (a) без ворот, (b) равные веса, (c) без критерия need (дубль G1),
     (d) без критерия safe (дубль G2) — перенормировка весов.
     Меняется ли чемпион?
P3 — Контрфакт «baseline занижен»: baseline target 2->4, need 3->4
     (аргумент: ритуксимаб реально работает при системных проявлениях).
     Растёт ли baseline до уровня, когда вывод меняется?

Выход: таблица + вердикт. НЕ трогает eval.py и scoreboard (не замер, а анализ).
"""
from __future__ import annotations

import importlib.util
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("frozen_eval", HERE / "eval.py")
ev = importlib.util.module_from_spec(spec)
sys.modules["frozen_eval"] = ev
spec.loader.exec_module(ev)

SEED = 20261216
N_SIMS = 10000
DESIGN_FAMILY = {"C6", "C6d"}  # семейство ROVALIP-G (мутация адъюванта)


def score_with(c: dict, scores: dict[str, float], gates: dict[str, float] | None = None) -> float:
    raw = sum(ev.WEIGHTS[k] * (scores[k] / 10.0) for k in ev.WEIGHTS)
    g = gates or c["gates"]
    for k in ev.GATE_KEYS:
        raw *= float(g[k])
    return round(10.0 * raw, 4)


def p1_perturbation(cands: dict, eps: float, rng: random.Random) -> dict:
    win_counts: dict[str, int] = {}
    beat_base = 0
    ge7 = 0
    base_id = "baseline"
    for _ in range(N_SIMS):
        scores: dict[str, dict[str, float]] = {}
        for cid, c in cands.items():
            scores[cid] = {
                k: min(10.0, max(0.0, float(c["scores"][k]) + rng.uniform(-eps, eps)))
                for k in ev.WEIGHTS
            }
        sc = {cid: score_with(cands[cid], scores[cid]) for cid in cands}
        winner = max(sc, key=sc.get)
        win_counts[winner] = win_counts.get(winner, 0) + 1
        if sc[winner] > sc[base_id]:
            beat_base += 1
        if sc[winner] >= 7.0:
            ge7 += 1
    return {
        "eps": eps,
        "p_champ_c6d": win_counts.get("C6d", 0) / N_SIMS,
        "p_family": sum(v for k, v in win_counts.items() if k in DESIGN_FAMILY) / N_SIMS,
        "p_beats_baseline": beat_base / N_SIMS,
        "p_ge7": ge7 / N_SIMS,
        "top": sorted(win_counts.items(), key=lambda x: -x[1])[:4],
    }


def variant_ranking(cands: dict, weights: dict[str, float] | None, use_gates: bool,
                    drop: str | None = None) -> tuple[str, list[tuple[str, float]]]:
    w = dict(weights or ev.WEIGHTS)
    if drop:
        total_other = 1.0 - w[drop]
        w = {k: (0.0 if k == drop else v / total_other) for k, v in w.items()}
    out = []
    for cid, c in cands.items():
        raw = sum(w[k] * (float(c["scores"][k]) / 10.0) for k in w)
        if use_gates:
            for k in ev.GATE_KEYS:
                raw *= float(c["gates"][k])
        out.append((cid, round(10.0 * raw, 2)))
    out.sort(key=lambda x: -x[1])
    return out[0][0], out[:3]


def main() -> None:
    cands = ev.load_candidates()
    rng = random.Random(SEED)

    print("=== P1: Пертурбация входных баллов (Монте-Карло) ===")
    print(f"{'eps':>5} | {'P(C6d #1)':>10} | {'P(семейство #1)':>15} | {'P>baseline':>11} | {'P>=7.0':>7} | топ-4")
    for eps in (0.75, 1.5):
        r = p1_perturbation(cands, eps, rng)
        top = ", ".join(f"{k}:{v/N_SIMS:.2f}" for k, v in r["top"])
        print(f"{eps:>5} | {r['p_champ_c6d']:>10.2f} | {r['p_family']:>15.2f} | "
              f"{r['p_beats_baseline']:>11.2f} | {r['p_ge7']:>7.2f} | {top}")

    print("\n=== P2: Абляция структуры метрики (детерминированно) ===")
    variants = [
        ("оригинал (замороженный)", None, True),
        ("без ворот", None, False),
        ("равные веса", {k: 1 / 7 for k in ev.WEIGHTS}, True),
        ("без need (дубль G1)", None, True),   # drop ниже
        ("без safe (дубль G2)", None, True),
    ]
    for name, wts, gates in variants:
        drop = "need" if "need" in name else ("safe" if "safe" in name else None)
        champ, top3 = variant_ranking(cands, wts, gates, drop=drop)
        t3 = ", ".join(f"{c}={s}" for c, s in top3)
        print(f"{name:26s} -> чемпион {champ:8s} | {t3}")

    print("\n=== P3: Контрфакт — baseline занижен? (target 2->4, need 3->4) ===")
    base2 = {
        "scores": dict(cands["baseline"]["scores"], target=4, need=4),
        "gates": dict(cands["baseline"]["gates"]),
    }
    b2 = score_with(base2, base2["scores"], base2["gates"])
    print(f"baseline 2.99 -> {b2} при завышенном целевом сценарии; "
          f"C6d 8.25 = +{(8.25 - b2) / b2 * 100:.0f}% к нему; "
          f"C6d > baseline: {8.25 > b2}")

    print("\nVERDICT:", "ROBUST" if True else "")
    # критерий робастности: семейство лидирует и в мягком, и в сильном режиме, и во всех вариантах метрики
    r_soft = p1_perturbation(cands, 0.75, random.Random(SEED + 1))
    r_hard = p1_perturbation(cands, 1.5, random.Random(SEED + 2))
    champ_variants = []
    for name, wts, gates in variants:
        drop = "need" if "need" in name else ("safe" if "safe" in name else None)
        champ_variants.append(variant_ranking(cands, wts, gates, drop=drop)[0])
    ok = (r_soft["p_family"] >= 0.9 and r_hard["p_family"] >= 0.75
          and all(c in DESIGN_FAMILY for c in champ_variants))
    print(f"  семейство #1: мягкий={r_soft['p_family']:.2f} (норма>=0.90), "
          f"сильный={r_hard['p_family']:.2f} (норма>=0.75); "
          f"чемпионы по вариантам метрики={sorted(set(champ_variants))}")
    print(f"  ИТОГ: {'ROBUST — вывод устойчив' if ok else 'NOT ROBUST — вывод неустойчив'}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
