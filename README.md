# Laboratory — исследовательский репозиторий 10/10 для Arena AI Agent

Репозиторий устроен так, чтобы ИИ-агент (в первую очередь **Arena AI Agent**) **работал долго, глубоко и автономно до результата 10/10**: использовал современные техники рассуждений, проверял идеи на реальных замерах и не останавливался на первом рабочем варианте.

> **Зачем здесь экономия токенов?** Не ради того, чтобы быстрее закончить, а чтобы вместить **максимум полезных итераций** без переполнения и потери фокуса (*context rot*).

---

## Что внутри (ключевые фишки)

### 1. Современные паттерны рассуждений без раздувания токенов
Все методы описаны в [`docs/REASONING_PATTERNS.md`](docs/REASONING_PATTERNS.md) и подгружаются **только по требованию** в зависимости от уровня сложности (`compute: L1|L2|L3`):
- **`L1` Fast:** 1-шаговый **ReAct** (мысль → действие → наблюдение).
- **`L2` Standard:** **Structured CoT** (цепочка рассуждений таблицей), **Plan-and-Verify**, **Reflexion**.
- **`L3` Deep R&D:** **ToT** (дерево мыслей с ранним отсечением `PRUNED`), **GoT** (гибридизация топ-веток), **Adversarial Red-Team** (состязательная критика), **Multi-Perspective Panel**, **Ablation** (удаление лишнего) и **Hypothesis Evolution** (цикл в духе *FunSearch / AlphaEvolve*).
- **Эпистемическая маркировка:** `[FACT]` (измерено/источник) · `[CALC]` (расчёт) · `[HYP]` (гипотеза) · `[GUESS]` (допущение).

### 2. Замороженный оценщик + эволюционная таблица рекордов
- `artifacts/eval.py` (создаётся флагом `--with-eval` или `lab.py add-eval`) запускает воспроизводимый замер и печатает строку `LAB_RESULT: {...}`.
- `python3 scripts/lab.py eval EXP-001 --auto-record` **автоматически** складывает полный сырой лог в `scratch/` (в `.gitignore`), записывает результат вместе с хэшем `eval_sha` в `scoreboard.jsonl` и обновляет чемпиона в `STATE.md`.
- `lab.py gate EXP-001` проверяет, что `eval.py` не подменялся между прогонами (совпадает `eval_sha`), не остался пустой заглушкой, а трассы `ToT`/`Red-Team`/`Ablation` реально заполнены.
- `python3 scripts/lab.py board EXP-001` показывает рейтинг кандидатов, Δ относительно baseline и родословную мутаций.

### 3. Трёхуровневая память (Progressive Disclosure)
| Уровень | Файлы | Когда читается |
| --- | --- | --- |
| **Tier 0** (всегда) | `AGENTS.md` + `INDEX.md` | На старте задачи |
| **Tier 1** (горячий) | `experiments/<id>/STATE.md` (≤ 120 строк) | При возврате к теме (через `lab.py context <id>`) |
| **Tier 2** (холодный) | `BRIEF.md`, `hypotheses.md`, `reasoning/`, `scoreboard.jsonl`, `log.md`, `RESULTS.md`, `artifacts/`, `docs/` | Точечно, только для текущего шага |
| **Вне контекста** | `scratch/`, `.lab-cache/`, `*.log`, `archive/` | Сырые дампы и закрытые темы |

Вся механика (создание шаблонов, трассы рассуждений, замеры, поиск, переиндексация, проверка бюджетов) вынесена в **Python CLI `scripts/lab.py`** (0 внешних зависимостей).

### 4. Заточено под Arena AI Agent
См. [`docs/ARENA_PLAYBOOK.md`](docs/ARENA_PLAYBOOK.md):
- sandbox (`bash` / Python) как источник истины вместо догадок;
- `web_search` + `fetch_page` на фазе `prior_art`;
- параллельные вызовы и интерактивные визуализации / live preview для наглядных тем;
- готовые промпты 10/10 (Deep R&D `L3`, эволюция чемпиона, Red-Team аудит, продолжение в новом чате, сжатие контекста).

---

## Структура репозитория

```text
Laboratory/
├── AGENTS.md                 # Короткий протокол-роутер (единый источник правды)
├── CLAUDE.md                 # Ссылка на AGENTS.md (для Claude Code)
├── .github/
│   └── copilot-instructions.md  # Ссылка на AGENTS.md (для Copilot)
├── INDEX.md                  # Автогенерируемый реестр тем, глубины L1–L3, базы знаний и архива
├── docs/                     # Читаются по требованию (не грузятся всегда!)
│   ├── REASONING_PATTERNS.md # CoT, Plan-and-Verify, ToT, GoT, ReAct, Reflexion, Red-Team, Panel, Evolve, Ablation
│   ├── ARENA_PLAYBOOK.md     # Инструменты Arena AI Agent + готовые промпты 10/10
│   ├── PROTOCOL.md           # Фазы цикла и адаптация под разные тематики
│   ├── NOVELTY_TOOLKIT.md    # 7 приёмов поиска нестандартных решений
│   └── TOKEN_OPTIMIZATION.md # Уровни памяти, бюджеты и компактификация
├── templates/                # Шаблоны экспериментов, карточек знаний и eval_harness.py
├── experiments/              # Активные исследования
│   └── EXP-000-example-context-tiers/  # Эталон L3: reasoning/, eval.py, scoreboard.jsonl
├── knowledge/                # База проверенных паттернов (PAT-XXX) и тупиков (DE-XXX)
├── inbox/                    # Быстрые сырые идеи (ideas.md)
├── archive/                  # Завершённые/закрытые темы
├── scratch/                  # Временные дампы и авто-логи eval.py (в .gitignore)
└── scripts/
    ├── lab.py                # CLI-утилита (0 зависимостей)
    └── test_lab.py           # Автотесты CLI
```

---

## Основные команды CLI

```bash
# Создать новое исследование (сразу с шаблоном оценщика eval.py и глубиной L3)
python3 scripts/lab.py new "Новый алгоритм сжатия логов" --domain algorithm --compute L3 --tags "compression,logs" --with-eval

# Получить минимальный контекст (STATE + топ-3 scoreboard + knowledge по тегам/links + индекс reasoning/)
python3 scripts/lab.py context EXP-001

# Сгенерировать компактный шаблон рассуждений (с уже подставленными тупиками!)
python3 scripts/lab.py reason EXP-001 --mode tot --save
# Доступные режимы: cot | plan | tot | got | redteam | reflexion | panel | ablation | evolve

# Запустить замороженный eval.py (полный лог → scratch/, LAB_RESULT → scoreboard.jsonl)
python3 scripts/lab.py eval EXP-001 --auto-record

# Записать замер вручную и посмотреть эволюционный рейтинг
python3 scripts/lab.py record EXP-001 --candidate H2 --metric tokens --score 1426 --direction lower --status win --note "Tier 0+1"
python3 scripts/lab.py board EXP-001
python3 scripts/lab.py gate EXP-001    # ворота качества: не остановилась ли тема слишком рано!

# Прочее: поиск, статус, база знаний, inbox, архив, аудит
python3 scripts/lab.py find "запрос"
python3 scripts/lab.py status EXP-001 --phase evaluate --compute L3 --links "EXP-000,PAT-001" --summary "..."
python3 scripts/lab.py promote EXP-001 "Название" --kind pattern|dead-end --summary "..."
python3 scripts/lab.py inbox "Сырая идея"
python3 scripts/lab.py archive EXP-001 --outcome completed
python3 scripts/lab.py unarchive EXP-001    # вернуть тему из архива обратно в experiments/
python3 scripts/lab.py tokens
python3 scripts/lab.py check --strict
```

Проверка работоспособности:
```bash
python3 -m unittest scripts/test_lab.py -v
python3 scripts/lab.py board EXP-000
python3 scripts/lab.py check --strict
```

---

## Как хранятся разные темы и можно ли вернуться к старой

Да — **именно так это и устроено**:
- 1-е исследование → отдельная папка `experiments/EXP-001-.../` (со своим `STATE.md`, гипотезами, `reasoning/`, кодом и `scoreboard.jsonl`).
- 2-е исследование → отдельная папка `experiments/EXP-002-.../`. Они **не мешают друг другу**.
- **Общая польза переносится:** если в `EXP-001` найден сильный приём или тупик, он выносится карточкой в `knowledge/`, и `EXP-002` автоматически увидит её по тегам или `links`.
- **Вернуться к любому исследованию можно когда угодно** — даже через месяц и в новом чате: просто напишите `продолжи EXP-001` (или `марафон EXP-001`), и агент загрузит `STATE.md`, таблицу рекордов и индекс трасс именно этой папки.
- Если тему убрали в `archive/`, вернуть её обратно в активные можно одной командой: `python3 scripts/lab.py unarchive EXP-001`.

---

## Как отправлять запросы (коротко — без простыней!)

Правила уже зашиты в `AGENTS.md`, поэтому в Arena AI Agent (и других агентах с авточтением `AGENTS.md`) достаточно **2–4 слов**:

| Что написать | Что агент сделает сам |
| --- | --- |
| `исследуй: <тема>` *(или просто новая тема)* | **Deep `L3` марафон:** `INDEX` → `new --compute L3 --with-eval` → глубокий `prior_art` → `ToT` (≥5 веток) + `GoT` → серия итераций `eval --auto-record` (≥5 замеров, не бросает на 1-м `win`!) → `Red-Team` + `Ablation` + `Panel` → `gate` → `RESULTS` + `promote` |
| `марафон <id>` *(или `глубже <id>`)* | Автономно гонит тему до плато (3 неудачи подряд **после** повторного `diverge`) и зелёного `lab.py gate <id>` |
| `быстро: <тема>` | Явно короткий `L1/L2` проход без тяжёлого `eval.py` |
| `продолжи <id>` *(или `дальше <id>`)* | `lab.py context` → выполняет шаги подряд без лишних вопросов, пока не дойдёт до цели/`gate`/лимита |
| `эволюция <id> 5` | 5 итераций (по умолчанию 5) мутации/скрещивания чемпиона против замороженного `eval.py` + `reflexion` |
| `критика <id>` | Жёсткий `Red-Team` разбор с реальным атакующим тестом (худший вход, масштаб ×10) |
| `тупик <id>` | 3+ обходных подхода мимо `Dead Ends` по `NOVELTY_TOOLKIT.md` |
| `идея: <текст>` | Сохранит сырую идею в `inbox/ideas.md` |
| `сожми <id>` | Ужмёт `STATE.md` ≤ 120 строк без потери тупиков |
| `итог <id>` | Проверит `lab.py gate <id>`, оформит `RESULTS.md`, перенесёт знания и (при закрытии) архивирует тему |

> Если запускаете в инструменте, который **не** читает `AGENTS.md` автоматически, просто добавьте в начало 2 слова: `По AGENTS.md: исследуй: <тема>`. Подробные расширенные промпты для тонкой настройки лежат в [`docs/ARENA_PLAYBOOK.md`](docs/ARENA_PLAYBOOK.md).
