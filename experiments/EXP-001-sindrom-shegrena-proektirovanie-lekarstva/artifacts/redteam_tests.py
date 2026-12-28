#!/usr/bin/env python3
"""EXP-001 Red-Team: реальные атаки на замороженный eval и чемпиона.

(Перенесено из scratch/ после очистки каталога — доказательства держим в artifacts/.)

Атаки:
  T1 gaming: «магическое лекарство» с идеальными claim'ами, но нулевой осуществимостью.
  T2 gaming: кандидат-«дублёр» baseline с ручным раздуванием одного критерия.
  T3 integrity: монотонность формулы (любой +1 к счёту не уменьшает итог).
  T4 integrity: сумма весов == 1.0, границы ворот.
  T5 stress: ворота реально кусаются — C6 при системной доставке (g2=0.8) и
             при отсутствии адреса симптому (g1=0.75).
  T6 scale x10: оценка узкого окна пациентов (HLA-тип + активное воспаление желез)
             — сколько пациентов реально подходит под ROVALIP-G.
"""
import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("frozen_eval", HERE / "eval.py")
ev = importlib.util.module_from_spec(spec)
sys.modules["frozen_eval"] = ev
spec.loader.exec_module(ev)

base = ev.load_candidates()
# чемпион динамический (мутации добавляют кандидатов): максимум по реестру
champ_id = max(base, key=lambda c: ev.score_candidate(base[c]))
failures = []

def check(name, cond, detail):
    print(f"[{'PASS' if cond else 'FAIL'}] {name}: {detail}")
    if not cond:
        failures.append(name)

# T1: magic cure — идеальные claim'ы, нет осуществимости/страт/POS, минимальные ворота
magic = {"scores": {"target": 10, "need": 10, "diff": 10, "safe": 10,
                    "feas": 1, "strat": 1, "pos": 1},
         "gates": {"g1": 0.75, "g2": 0.8, "g3": 0.85}}
ms = ev.score_candidate(magic)
champ = ev.score_candidate(base[champ_id])
print(f"[INFO] текущий чемпион по реестру: {champ_id} = {champ}")
check("T1a magic-with-low-gates", ms < champ, f"magic={ms} < {champ_id}={champ}")
magic2 = dict(magic, gates={"g1": 1.0, "g2": 1.0, "g3": 1.0})
ms2 = ev.score_candidate(magic2)
check("T1b magic-perfect-gates", ms2 < champ, f"magic={ms2} < {champ_id}={champ}")

# T2: дублёр baseline с раздутым одним критерием (diff 1->10)
dup = {"scores": dict(base["baseline"]["scores"], diff=10),
       "gates": dict(base["baseline"]["gates"])}
ds = ev.score_candidate(dup)
check("T2 one-criterion inflation", ds < champ and ds < ev.score_candidate(base["C4"]),
      f"dubler={ds} < C4={ev.score_candidate(base['C4'])}")

# T3: монотонность
ok_mono = True
for cid, c in base.items():
    for k in ev.WEIGHTS:
        c2 = {"scores": dict(c["scores"]), "gates": dict(c["gates"])}
        if c2["scores"][k] < 10:
            c2["scores"][k] += 1
            if ev.score_candidate(c2) < ev.score_candidate(c) - 1e-9:
                ok_mono = False
check("T3 monotonicity", ok_mono, f"все +1 по критерию не уменьшают score ({len(base)} кандидатов)")

# T4: целостность заморозки
check("T4a weights sum", round(sum(ev.WEIGHTS.values()), 6) == 1.0, f"sum={sum(ev.WEIGHTS.values())}")
check("T4b gate range", all(ev.GATE_RANGE[0] <= c["gates"][k] <= ev.GATE_RANGE[1]
                            for c in base.values() for k in ev.GATE_KEYS), "все ворота в [0.70,1.00]")

# T5: ворота кусаются
g1_drop = ev.score_candidate({**base["C6"], "gates": {"g1": 0.75, "g2": 1.0, "g3": 1.0}})
g2_drop = ev.score_candidate({**base["C6"], "gates": {"g1": 1.0, "g2": 0.8, "g3": 1.0}})
check("T5a G1 bite", g1_drop < champ, f"C6@G1=0.75 -> {g1_drop}")
check("T5b G2 bite", g2_drop < champ, f"C6@G2=0.80 -> {g2_drop}")
check("T5c systemic C6 still above baseline",
      g2_drop > ev.score_candidate(base["baseline"]), f"{g2_drop} > baseline")

# T6: scale x10 — окно пациентов (доля pSS подходит под ROVALIP-G)
pss = 1000  # условная когорта pSS
share_anti_ro = 0.70      # [FACT] ~70% anti-Ro+
share_hla_dr3 = 0.45      # [FACT-диапазон 0.43-0.50] DRB1*03:01 среди anti-Ro+:
                          #   French study: 44% (anti-SSA+SSB); Tunisian pSS: 43%
share_active_gland = 0.60 # [GUESS] активное воспаление желез в допустимом окне
eligible = pss * share_anti_ro * share_hla_dr3 * share_active_gland
print(f"[INFO] T6: из 1000 pSS под ROVALIP-G (сейчас) ~{eligible:.0f} ({eligible/pss:.0%}) — "
      f"утиль-стратификация обязательна; расширение эпитопным коктейлем -> до ~{pss*0.70*0.75*0.60:.0f}")

print("\nRED-TEAM VERDICT:", "SURVIVED" if not failures else f"BROKEN: {failures}")
sys.exit(1 if failures else 0)
