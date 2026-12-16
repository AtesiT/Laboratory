---
id: {{ID}}
title: {{TITLE}}
status: active
phase: frame
domain: {{DOMAIN}}
compute: L3
tags: {{TAGS}}
links: []
created: {{DATE}}
updated: {{DATE}}
best: "baseline не измерен"
summary: "Черновик исследования — требуется постановка задачи в BRIEF.md."
---

# {{ID}} — {{TITLE}} (STATE, Tier 1)

> Горячий контекст (держи ≤ 120 строк). Для продолжения используй `lab.py context {{ID}}` (или читай этот файл).

## Цель (1–2 строки)
- _Заполнить после `BRIEF.md`._

## Текущее состояние
- Фаза: `frame` · Глубина: `L3` (см. `docs/REASONING_PATTERNS.md`)
- Лучший результат: `baseline не измерен`
- Активная гипотеза / чемпион: `—`

## Следующий конкретный шаг
1. Заполнить `BRIEF.md` (цель, ограничения, baseline, метрика успеха), затем перейти в `prior_art` / `diverge` (`lab.py reason {{ID}} --mode tot --save`).

## Тупики (Dead Ends — не повторять!)
- _Пока нет._

## Карта файлов (читать только по необходимости)
- `BRIEF.md` — постановка задачи, ограничения, baseline, критерии успеха.
- `hypotheses.md` — банк ортогональных идей, ToT-оценки, карточки гипотез.
- `reasoning/` — глубокие трассы рассуждений (`tot`, `got`, `redteam`, `reflexion`, `ablation`).
- `scoreboard.jsonl` — журнал замеров кандидатов (`lab.py board {{ID}}`).
- `log.md` — подробный журнал рассуждений и прогонов (холодный файл).
- `RESULTS.md` — итоговое сравнение с baseline и выводы.
- `artifacts/` — прототипы, код, `eval.py`, симуляции, схемы.
- Проверка готовности перед финалом: `python3 scripts/lab.py gate {{ID}}`.
