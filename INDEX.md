# INDEX.md — Реестр лаборатории (Tier 0)

> Автогенерируется командой `python3 scripts/lab.py index`. Руками не править.
> Для работы над конкретной темой используй `python3 scripts/lab.py context <ID>`.

Сводка: в `experiments/` `2` · в архиве `0` · паттернов `2` · тупиков `1` · идей в inbox `1`

## Эксперименты (`experiments/`)

| ID | Статус | Фаза | Глубина | Область | Тема | Выжимка / лучший результат | Путь |
| --- | --- | --- | :---: | --- | --- | --- | --- |
| `EXP-000` | `completed` | `distill` | `L3` | `meta` | Пример — трёхуровневый контекст для эко… | Образец эксперимента: разделение Tier 0/1/2 удерживает старт сессии… | `experiments/EXP-000-example-context-tiers/STATE.md` |
| `EXP-001` | `active` | `distill` | `L3` | `science` | Синдром Шегрена: проектирование лекарст… | Критика №2 закрыта: 9 фактических ошибок исправлено; robustness ROB… | `experiments/EXP-001-sindrom-shegrena-proektirovanie-lekarstva/STATE.md` |

## База знаний (`knowledge/`)

### Проверенные паттерны
- `PAT-001` — [Разделение горячего и холодного контекста](knowledge/patterns/PAT-001-hot-cold-context.md): Короткий STATE.md + INDEX.md вместо чтения всех файлов и логов при старте сессии.
- `PAT-002` — [Якоря реального пайплайна в рубрике + мультипликативн…](knowledge/patterns/PAT-002-rubric-anchors-gates.md): Якоря реального пайплайна в рубрике + мультипликативные ворота против ригинга

### Глобальные тупики (не повторять)
- `DE-001` — [Монолитный файл заметок без лимита строк](knowledge/dead-ends/DE-001-monolithic-log.md): Один общий RESEARCH.md растёт линейно с итерациями и сжигает токены при каждом возврате.

## Архив (`archive/`)

_Пусто._

## Быстрые ссылки
- Рассуждения: `docs/REASONING_PATTERNS.md` · Arena AI Agent: `docs/ARENA_PLAYBOOK.md`
- Протокол: `docs/PROTOCOL.md` · Новизна: `docs/NOVELTY_TOOLKIT.md` · Экономия токенов: `docs/TOKEN_OPTIMIZATION.md`
- Входящие идеи: `inbox/ideas.md` (записей: 1)
