#!/usr/bin/env python3
"""CLI-утилита для управления исследовательской лабораторией Laboratory.

Работает только на стандартной библиотеке Python 3.10+.
Главная задача: забирать на себя механику (шаблоны, трассы рассуждений,
таблицу рекордов, запуск eval с отводом логов в scratch/, поиск, индексацию,
аудит бюджетов), чтобы ИИ-агент получал качество 10/10 без лишних токенов.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
EXPERIMENTS_DIR = ROOT / "experiments"
ARCHIVE_DIR = ROOT / "archive"
KNOWLEDGE_DIR = ROOT / "knowledge"
PATTERNS_DIR = KNOWLEDGE_DIR / "patterns"
DEAD_ENDS_DIR = KNOWLEDGE_DIR / "dead-ends"
TEMPLATES_DIR = ROOT / "templates"
EXP_TEMPLATE_DIR = TEMPLATES_DIR / "experiment"
KNOWLEDGE_TEMPLATE = TEMPLATES_DIR / "knowledge_card.md"
EVAL_TEMPLATE = TEMPLATES_DIR / "eval_harness.py"
INBOX_FILE = ROOT / "inbox" / "ideas.md"
INDEX_FILE = ROOT / "INDEX.md"
AGENTS_FILE = ROOT / "AGENTS.md"
SCRATCH_DIR = ROOT / "scratch"

REQUIRED_EXP_FILES = ("STATE.md", "BRIEF.md", "hypotheses.md", "log.md", "RESULTS.md")
VALID_STATUSES = ("active", "paused", "completed", "dead_end", "archived")
VALID_PHASES = ("frame", "prior_art", "diverge", "hypothesize", "prototype", "evaluate", "distill")
VALID_COMPUTE = ("L1", "L2", "L3")
VALID_RECORD_STATUSES = ("baseline", "win", "keep", "prune", "dead_end")
VALID_EPISTEMIC = ("FACT", "CALC", "HYP", "GUESS")
REASON_MODES = ("cot", "plan", "tot", "got", "redteam", "reflexion", "panel", "ablation", "evolve")

# Бюджеты для контроля разрастания контекста (предупреждения в `check`)
BUDGET_AGENTS_LINES = 100
BUDGET_AGENTS_TOKENS = 1500
BUDGET_STATE_LINES = 120
BUDGET_STATE_TOKENS = 1800
BUDGET_INDEX_TOKENS = 1800

EXP_FM_ORDER = ("id", "title", "status", "phase", "domain", "compute", "tags", "links", "created", "updated", "best", "outcome", "summary")
CARD_FM_ORDER = ("id", "title", "kind", "source", "tags", "created", "updated", "summary")

VALUE_FLAGS_ALLOW_DASH = {"--best", "--summary", "--tags", "--links", "--slug", "--domain", "--outcome", "--score", "--note", "--cost"}

CYRILLIC_MAP = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "",
    "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}

TEXT_EXTENSIONS = {".md", ".txt", ".py", ".sh", ".json", ".jsonl", ".yaml", ".yml", ".toml", ".csv"}
MAX_SEARCH_FILE_BYTES = 200_000


def today_str() -> str:
    return dt.date.today().isoformat()


def now_stamp() -> str:
    return dt.datetime.now().strftime("%Y%m%d-%H%M%S")


def estimate_tokens(text: str) -> int:
    """Консервативная оценка токенов (учитывает стоимость кириллицы в BPE)."""
    if not text:
        return 0
    ascii_chars = sum(1 for ch in text if ord(ch) < 128)
    non_ascii_chars = len(text) - ascii_chars
    return math.ceil(ascii_chars / 4.0 + non_ascii_chars / 2.2)


def slugify(text: str, max_len: int = 42) -> str:
    out = []
    for ch in text.lower():
        if ch in CYRILLIC_MAP:
            out.append(CYRILLIC_MAP[ch])
        elif ("a" <= ch <= "z") or ("0" <= ch <= "9"):
            out.append(ch)
        else:
            out.append("-")
    slug = re.sub(r"-+", "-", "".join(out)).strip("-")
    if len(slug) > max_len:
        slug = slug[:max_len].rstrip("-")
    return slug or "topic"


def parse_tags(raw: str | None) -> list[str]:
    if not raw:
        return []
    seen: list[str] = []
    for part in raw.split(","):
        tag = part.strip().lower()
        if tag and tag not in seen:
            seen.append(tag)
    return seen


def parse_links(raw: str | None) -> list[str]:
    if not raw:
        return []
    seen: list[str] = []
    for part in raw.split(","):
        item = part.strip().upper()
        if item and item not in seen:
            seen.append(item)
    return seen


def _parse_scalar(val: str) -> Any:
    val = val.strip()
    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        if not inner:
            return []
        items = []
        for item in inner.split(","):
            s = item.strip()
            if (s.startswith('"') and s.endswith('"')) or (s.startswith("'") and s.endswith("'")):
                s = s[1:-1]
            if s:
                items.append(s)
        return items
    if val.startswith('"') and val.endswith('"') and len(val) >= 2:
        try:
            return json.loads(val)
        except json.JSONDecodeError:
            return val[1:-1]
    if val.startswith("'") and val.endswith("'") and len(val) >= 2:
        return val[1:-1]
    return val


def _format_scalar(val: Any) -> str:
    if isinstance(val, list):
        return "[" + ", ".join(str(x).strip() for x in val if str(x).strip()) + "]"
    s = str(val).replace("\n", " ").strip()
    if not s:
        return '""'
    needs_quotes = (
        any(ch in s for ch in (":", "#", "[", "]", "{", "}", ","))
        or s.startswith(('"', "'", "-", "?"))
    )
    if needs_quotes:
        return json.dumps(s, ensure_ascii=False)
    return s


def parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Парсит плоский YAML-подмножественный frontmatter в начале markdown-файла."""
    norm = text.replace("\r\n", "\n")
    if not norm.startswith("---\n"):
        return {}, norm
    end = norm.find("\n---\n", 4)
    if end == -1:
        if norm.endswith("\n---"):
            end = len(norm) - 4
            body = ""
        else:
            return {}, norm
    else:
        body = norm[end + 5 :]
    raw_block = norm[4:end]
    meta: dict[str, Any] = {}
    for line in raw_block.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if ":" not in line:
            continue
        key, val = line.split(":", 1)
        key = key.strip()
        if key:
            meta[key] = _parse_scalar(val)
    return meta, body


def render_frontmatter(meta: dict[str, Any], body: str, preferred_order: tuple[str, ...] = ()) -> str:
    lines = ["---"]
    emitted: set[str] = set()
    for key in preferred_order:
        if key in meta:
            lines.append(f"{key}: {_format_scalar(meta[key])}")
            emitted.add(key)
    for key, val in meta.items():
        if key not in emitted:
            lines.append(f"{key}: {_format_scalar(val)}")
    lines.append("---")
    body_clean = body.lstrip("\n")
    return "\n".join(lines) + "\n\n" + body_clean


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def iter_experiment_dirs(include_archive: bool = False) -> list[tuple[Path, bool]]:
    items: list[tuple[Path, bool]] = []
    if EXPERIMENTS_DIR.exists():
        for p in sorted(EXPERIMENTS_DIR.iterdir()):
            if p.is_dir() and not p.name.startswith("."):
                items.append((p, False))
    if include_archive and ARCHIVE_DIR.exists():
        for p in sorted(ARCHIVE_DIR.iterdir()):
            if p.is_dir() and not p.name.startswith("."):
                items.append((p, True))
    return items


def load_experiment(path: Path, is_archived: bool = False) -> dict[str, Any]:
    state_file = path / "STATE.md"
    if state_file.exists():
        meta, _ = parse_frontmatter(read_text(state_file))
    else:
        meta = {}
    if meta.get("id"):
        exp_id = str(meta["id"])
    else:
        m = re.match(r"^(EXP-\d+)", path.name)
        exp_id = m.group(1) if m else path.name
    return {
        "id": exp_id,
        "title": str(meta.get("title") or path.name),
        "status": str(meta.get("status") or ("archived" if is_archived else "active")),
        "phase": str(meta.get("phase") or "frame"),
        "domain": str(meta.get("domain") or "other"),
        "compute": str(meta.get("compute") or "L2"),
        "tags": meta.get("tags") if isinstance(meta.get("tags"), list) else [],
        "links": [str(x).upper() for x in meta.get("links", [])] if isinstance(meta.get("links"), list) else [],
        "created": str(meta.get("created") or ""),
        "updated": str(meta.get("updated") or ""),
        "best": str(meta.get("best") or "—"),
        "summary": str(meta.get("summary") or "—"),
        "outcome": str(meta.get("outcome") or ""),
        "path": path,
        "rel_path": path.relative_to(ROOT).as_posix(),
        "archived": is_archived,
        "has_state": state_file.exists(),
        "meta": meta,
    }


def load_knowledge_cards(kind_dir: Path, kind: str) -> list[dict[str, Any]]:
    cards: list[dict[str, Any]] = []
    if not kind_dir.exists():
        return cards
    for p in sorted(kind_dir.glob("*.md")):
        meta, _ = parse_frontmatter(read_text(p))
        cards.append({
            "id": str(meta.get("id") or p.stem),
            "title": str(meta.get("title") or p.stem),
            "kind": str(meta.get("kind") or kind),
            "source": str(meta.get("source") or "—"),
            "tags": meta.get("tags") if isinstance(meta.get("tags"), list) else [],
            "updated": str(meta.get("updated") or ""),
            "summary": str(meta.get("summary") or "—"),
            "path": p,
            "rel_path": p.relative_to(ROOT).as_posix(),
        })
    return cards


def all_knowledge_cards() -> list[dict[str, Any]]:
    return load_knowledge_cards(PATTERNS_DIR, "pattern") + load_knowledge_cards(DEAD_ENDS_DIR, "dead-end")


def find_experiment(exp_ref: str, include_archive: bool = True) -> dict[str, Any]:
    ref_norm = exp_ref.strip().upper()
    if ref_norm.isdigit():
        ref_norm = f"EXP-{int(ref_norm):03d}"
    for p, archived in iter_experiment_dirs(include_archive=include_archive):
        exp = load_experiment(p, archived)
        if exp["id"].upper() == ref_norm or p.name.upper() == exp_ref.strip().upper():
            return exp
    raise SystemExit(f"Ошибка: эксперимент '{exp_ref}' не найден.")


def next_prefixed_id(prefix: str, existing_ids: list[str], start: int = 1) -> str:
    nums = [0] if start == 1 else []
    pattern = re.compile(rf"^{re.escape(prefix)}-(\d+)$", re.IGNORECASE)
    for raw in existing_ids:
        m = pattern.match(raw.strip())
        if m:
            nums.append(int(m.group(1)))
    nxt = max(nums, default=start - 1) + 1
    if nxt < start:
        nxt = start
    return f"{prefix}-{nxt:03d}"


def count_inbox_items() -> int:
    if not INBOX_FILE.exists():
        return 0
    return sum(1 for line in read_text(INBOX_FILE).splitlines() if re.match(r"^\s*-\s+\[\d{4}-\d{2}-\d{2}\]", line))


def _md_cell(text: str, max_len: int = 90) -> str:
    cleaned = " ".join(str(text).split()).replace("|", "/")
    if len(cleaned) > max_len:
        return cleaned[: max_len - 1].rstrip() + "…"
    return cleaned or "—"


def scoreboard_path(exp_path: Path) -> Path:
    return exp_path / "scoreboard.jsonl"


def load_scoreboard(exp_path: Path) -> list[dict[str, Any]]:
    sb = scoreboard_path(exp_path)
    if not sb.exists():
        return []
    rows: list[dict[str, Any]] = []
    for lineno, line in enumerate(read_text(sb).splitlines(), start=1):
        s = line.strip()
        if not s:
            continue
        try:
            obj = json.loads(s)
        except json.JSONDecodeError as exc:
            raise SystemExit(f"Ошибка JSON в {sb.relative_to(ROOT).as_posix()}:{lineno}: {exc}") from exc
        if isinstance(obj, dict):
            rows.append(obj)
    return rows


def append_scoreboard_record(exp: dict[str, Any], rec: dict[str, Any], update_state: bool = True) -> dict[str, Any]:
    existing = load_scoreboard(exp["path"])
    metric = str(rec["metric"]).strip()
    if not metric:
        raise SystemExit("Ошибка: поле metric не может быть пустым.")
    prior_metric_rows = [r for r in existing if str(r.get("metric") or "") == metric]
    raw_dir = rec.get("direction")
    if raw_dir is None or str(raw_dir).strip() == "":
        direction = str(prior_metric_rows[0].get("direction") or "higher").strip().lower() if prior_metric_rows else "higher"
    else:
        direction = str(raw_dir).strip().lower()
    if direction not in ("lower", "higher"):
        raise SystemExit(f"Ошибка: direction должен быть lower или higher, получено '{direction}'.")
    if prior_metric_rows:
        existing_dir = str(prior_metric_rows[0].get("direction") or "").strip().lower()
        if existing_dir and existing_dir != direction:
            raise SystemExit(
                f"Ошибка: конфликт direction для metric='{metric}': раньше было '{existing_dir}', сейчас '{direction}'."
            )
    raw_score = rec["score"]
    if isinstance(raw_score, bool):
        raise SystemExit(f"Ошибка: score должен быть числом, получено bool ({raw_score}).")
    try:
        score = float(raw_score)
    except (TypeError, ValueError) as exc:
        raise SystemExit(f"Ошибка: некорректный score='{raw_score}'.") from exc
    if not math.isfinite(score):
        raise SystemExit(f"Ошибка: score должен быть конечным числом, получено '{raw_score}'.")
    status = str(rec.get("status") or "keep").strip()
    if status not in VALID_RECORD_STATUSES:
        raise SystemExit(f"Ошибка: status записи '{status}' не из {VALID_RECORD_STATUSES}.")
    epistemic = str(rec.get("epistemic") or "FACT").strip().upper()
    if epistemic not in VALID_EPISTEMIC:
        raise SystemExit(f"Ошибка: epistemic '{epistemic}' не из {VALID_EPISTEMIC}.")

    # Проверка, не помечен ли регрессирующий результат как win
    prior_summary = summarize_scoreboard(existing, metric=metric)
    prior_champ = prior_summary["champion"]
    if status == "win" and prior_champ is not None:
        prev_val = float(prior_champ["score"])
        is_better = (score < prev_val) if direction == "lower" else (score > prev_val)
        if not is_better:
            print(f"WARN: кандидат '{rec['candidate']}' ({score}) не улучшил чемпиона '{prior_champ['candidate']}' ({prev_val}) для metric={metric} ({direction}).")

    next_iter = max((int(r.get("iter", idx)) for idx, r in enumerate(existing, start=1)), default=0) + 1
    entry: dict[str, Any] = {
        "iter": next_iter,
        "date": today_str(),
        "candidate": str(rec["candidate"]).strip(),
        "parent": str(rec.get("parent") or "").strip(),
        "metric": metric,
        "score": round(score, 6) if score != int(score) else int(score),
        "direction": direction,
        "status": status,
        "cost": str(rec.get("cost") or "").strip(),
        "epistemic": epistemic,
        "note": str(rec.get("note") or "").strip(),
    }
    if rec.get("eval_sha"):
        entry["eval_sha"] = str(rec["eval_sha"]).strip()

    sb = scoreboard_path(exp["path"])
    sb.parent.mkdir(parents=True, exist_ok=True)
    with sb.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    # Проверяем, побил ли кандидат текущий рекорд (среди не-pruned/не-dead_end)
    if update_state and exp["has_state"] and entry["status"] not in ("prune", "dead_end"):
        all_rows = existing + [entry]
        summary = summarize_scoreboard(all_rows, metric=metric)
        champ = summary["champion"]
        if champ and champ["iter"] == entry["iter"]:
            delta_s = f" ({summary['delta_pct']} vs baseline)" if summary["delta_pct"] else ""
            best_label = f"{entry['candidate']}: {entry['score']} {metric}{delta_s} [{entry['epistemic']}]"
            state_fp = exp["path"] / "STATE.md"
            meta, body = parse_frontmatter(read_text(state_fp))
            meta["best"] = best_label
            meta["updated"] = today_str()
            write_text(state_fp, render_frontmatter(meta, body, EXP_FM_ORDER))
            write_index()
    return entry


def _format_delta(score: float, baseline: float, direction: str) -> str:
    if baseline == 0:
        diff = score - baseline
        sign = "+" if diff > 0 else ""
        return f"{sign}{diff:.3g}"
    pct = ((score - baseline) / abs(baseline)) * 100.0
    sign = "+" if pct > 0 else ""
    good = (pct < 0) if direction == "lower" else (pct > 0)
    marker = "" if pct == 0 else (" ✓" if good else " ✗")
    return f"{sign}{pct:.1f}%{marker}"


def summarize_scoreboard(records: list[dict[str, Any]], metric: str | None = None) -> dict[str, Any]:
    if not records:
        return {"metric": metric or "", "direction": "higher", "baseline": None, "champion": None, "ranked": [], "delta_pct": "", "pruned": 0}
    target_metric = metric or str(records[0].get("metric") or "")
    scoped = [r for r in records if str(r.get("metric") or "") == target_metric]
    if not scoped:
        return {"metric": target_metric, "direction": "higher", "baseline": None, "champion": None, "ranked": [], "delta_pct": "", "pruned": 0}
    direction = str(scoped[0].get("direction") or "higher")
    reverse = direction == "higher"
    baseline = next((r for r in scoped if r.get("status") == "baseline"), scoped[0])
    active = [r for r in scoped if r.get("status") not in ("prune", "dead_end")]
    pruned = len(scoped) - len(active)
    ranked_active = sorted(active, key=lambda r: float(r["score"]), reverse=reverse)
    ranked_pruned = sorted([r for r in scoped if r.get("status") in ("prune", "dead_end")], key=lambda r: float(r["score"]), reverse=reverse)
    champion = ranked_active[0] if ranked_active else None
    delta_pct = ""
    if champion and baseline and champion is not baseline:
        b_val = float(baseline["score"])
        c_val = float(champion["score"])
        if b_val != 0:
            pct = ((c_val - b_val) / abs(b_val)) * 100.0
            delta_pct = f"{'+' if pct > 0 else ''}{pct:.1f}%"
    return {
        "metric": target_metric,
        "direction": direction,
        "baseline": baseline,
        "champion": champion,
        "ranked": ranked_active + ranked_pruned,
        "delta_pct": delta_pct,
        "pruned": pruned,
    }


def extract_dead_ends_snippet(state_text: str) -> str:
    m = re.search(r"^##\s+Тупики.*?\n(.*?)(?=^##\s+|\Z)", state_text, flags=re.MULTILINE | re.DOTALL)
    if not m:
        return "- _Нет записанных тупиков._"
    block = m.group(1).strip()
    return block or "- _Нет записанных тупиков._"


def extract_reasoning_index(exp_path: Path) -> list[str]:
    rdir = exp_path / "reasoning"
    if not rdir.exists():
        return []
    out: list[str] = []
    for fp in sorted(rdir.glob("*.md")):
        first_h = ""
        for line in read_text(fp).splitlines():
            if line.startswith("# "):
                first_h = line[2:].strip()
                break
        label = f" — {first_h}" if first_h else ""
        out.append(f"- `reasoning/{fp.name}`{label}")
    return out


def copy_eval_harness(exp: dict[str, Any], force: bool = False) -> Path:
    if not EVAL_TEMPLATE.exists():
        raise SystemExit(f"Ошибка: не найден шаблон {EVAL_TEMPLATE}")
    dest = exp["path"] / "artifacts" / "eval.py"
    if dest.exists() and not force:
        raise SystemExit(f"Ошибка: {dest.relative_to(ROOT).as_posix()} уже существует (используй --force).")
    text = read_text(EVAL_TEMPLATE).replace("{{ID}}", exp["id"]).replace("{{TITLE}}", exp["title"])
    write_text(dest, text)
    dest.chmod(0o755)
    return dest


def build_index_content() -> str:
    active_exps = [load_experiment(p, False) for p, _ in iter_experiment_dirs(include_archive=False)]
    archived_exps = [load_experiment(p, True) for p, arch in iter_experiment_dirs(include_archive=True) if arch]
    patterns = load_knowledge_cards(PATTERNS_DIR, "pattern")
    dead_ends = load_knowledge_cards(DEAD_ENDS_DIR, "dead-end")
    inbox_count = count_inbox_items()

    lines = [
        "# INDEX.md — Реестр лаборатории (Tier 0)",
        "",
        "> Автогенерируется командой `python3 scripts/lab.py index`. Руками не править.",
        "> Для работы над конкретной темой используй `python3 scripts/lab.py context <ID>`.",
        "",
        f"Сводка: в `experiments/` `{len(active_exps)}` · в архиве `{len(archived_exps)}` · паттернов `{len(patterns)}` · тупиков `{len(dead_ends)}` · идей в inbox `{inbox_count}`",
        "",
        "## Эксперименты (`experiments/`)",
        "",
    ]
    if active_exps:
        lines += [
            "| ID | Статус | Фаза | Глубина | Область | Тема | Выжимка / лучший результат | Путь |",
            "| --- | --- | --- | :---: | --- | --- | --- | --- |",
        ]
        for e in active_exps:
            note = e["summary"] if e["summary"] != "—" else e["best"]
            lines.append(
                f"| `{e['id']}` | `{e['status']}` | `{e['phase']}` | `{e['compute']}` | `{e['domain']}` | "
                f"{_md_cell(e['title'], 40)} | {_md_cell(note, 68)} | `{e['rel_path']}/STATE.md` |"
            )
    else:
        lines.append("_Пока нет экспериментов. Создай: `python3 scripts/lab.py new \"Тема\"`._")

    lines += ["", "## База знаний (`knowledge/`)", ""]
    if patterns:
        lines.append("### Проверенные паттерны")
        for c in patterns:
            lines.append(f"- `{c['id']}` — [{_md_cell(c['title'], 54)}]({c['rel_path']}): {_md_cell(c['summary'], 90)}")
    else:
        lines.append("- Паттерны: _пока нет._")

    if dead_ends:
        lines.append("")
        lines.append("### Глобальные тупики (не повторять)")
        for c in dead_ends:
            lines.append(f"- `{c['id']}` — [{_md_cell(c['title'], 54)}]({c['rel_path']}): {_md_cell(c['summary'], 90)}")
    else:
        lines.append("- Тупики: _пока нет._")

    lines += ["", "## Архив (`archive/`)", ""]
    if archived_exps:
        for e in archived_exps:
            out = f" ({e['outcome']})" if e["outcome"] else ""
            lines.append(f"- `{e['id']}`{out} — {_md_cell(e['title'], 48)}: {_md_cell(e['summary'], 78)} (`{e['rel_path']}`)")
    else:
        lines.append("_Пусто._")

    lines += [
        "",
        "## Быстрые ссылки",
        "- Рассуждения: `docs/REASONING_PATTERNS.md` · Arena AI Agent: `docs/ARENA_PLAYBOOK.md`",
        "- Протокол: `docs/PROTOCOL.md` · Новизна: `docs/NOVELTY_TOOLKIT.md` · Экономия токенов: `docs/TOKEN_OPTIMIZATION.md`",
        f"- Входящие идеи: `inbox/ideas.md` (записей: {inbox_count})",
        "",
    ]
    return "\n".join(lines)


def write_index() -> int:
    content = build_index_content()
    write_text(INDEX_FILE, content)
    return estimate_tokens(content)


def cmd_index(_args: argparse.Namespace) -> int:
    toks = write_index()
    active_n = len(iter_experiment_dirs(False))
    arch_n = len(iter_experiment_dirs(True)) - active_n
    print(f"INDEX.md обновлён: в experiments/={active_n}, архив={arch_n}, ~{toks} tok")
    return 0


def cmd_new(args: argparse.Namespace) -> int:
    if not EXP_TEMPLATE_DIR.exists():
        raise SystemExit(f"Ошибка: не найден шаблон {EXP_TEMPLATE_DIR}")
    if not args.title.strip():
        raise SystemExit("Ошибка: название темы не может быть пустым.")
    if args.compute not in VALID_COMPUTE:
        raise SystemExit(f"Ошибка: --compute должен быть из {VALID_COMPUTE}")
    existing_ids = [load_experiment(p, arch)["id"] for p, arch in iter_experiment_dirs(True)]
    exp_id = next_prefixed_id("EXP", existing_ids, start=1)
    slug = slugify(args.slug or args.title)
    dest = EXPERIMENTS_DIR / f"{exp_id}-{slug}"
    if dest.exists():
        raise SystemExit(f"Ошибка: папка уже существует: {dest}")

    EXPERIMENTS_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copytree(EXP_TEMPLATE_DIR, dest)

    tags = parse_tags(args.tags)
    tags_str = _format_scalar(tags)
    replacements = {
        "{{ID}}": exp_id,
        "{{TITLE}}": args.title.strip(),
        "{{DOMAIN}}": (args.domain or "other").strip().lower(),
        "{{TAGS}}": tags_str,
        "{{DATE}}": today_str(),
    }
    for fpath in dest.rglob("*.md"):
        text = read_text(fpath)
        for k, v in replacements.items():
            text = text.replace(k, v)
        if fpath.name == "STATE.md":
            meta, body = parse_frontmatter(text)
            meta["title"] = args.title.strip()
            meta["tags"] = tags
            meta["compute"] = args.compute
            if args.summary:
                meta["summary"] = args.summary.strip()
            text = render_frontmatter(meta, body, EXP_FM_ORDER)
        write_text(fpath, text)

    eval_note = ""
    if args.with_eval:
        exp_obj = load_experiment(dest, False)
        ev_path = copy_eval_harness(exp_obj)
        eval_note = f" + {ev_path.relative_to(ROOT).as_posix()}"

    toks = write_index()
    print(f"Создано: {dest.relative_to(ROOT).as_posix()}{eval_note} (INDEX.md ~{toks} tok)")
    print(f"Дальше: заполни BRIEF.md, затем `lab.py reason {exp_id} --mode tot --save` или `lab.py context {exp_id}`.")
    return 0


def cmd_add_eval(args: argparse.Namespace) -> int:
    exp = find_experiment(args.exp_id, include_archive=False)
    dest = copy_eval_harness(exp, force=args.force)
    print(f"Создан замороженный оценщик: {dest.relative_to(ROOT).as_posix()}")
    print(f"Запуск: python3 scripts/lab.py eval {exp['id']} --auto-record")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    exps = [load_experiment(p, arch) for p, arch in iter_experiment_dirs(args.include_archive)]
    if args.status:
        exps = [e for e in exps if e["status"] == args.status]
    if args.tag:
        t = args.tag.strip().lower()
        exps = [e for e in exps if t in [x.lower() for x in e["tags"]]]
    if not exps:
        print("Экспериментов по фильтру нет.")
        return 0
    for e in exps:
        tags_s = f" [{', '.join(e['tags'])}]" if e["tags"] else ""
        arch_s = " (archive)" if e["archived"] else ""
        print(f"{e['id']} | {e['updated']:10s} | {e['status']:9s} | {e['phase']:11s} | {e['compute']} | {e['domain']:12s} | {e['title']}{tags_s}{arch_s}")
    return 0


def cmd_context(args: argparse.Namespace) -> int:
    exp = find_experiment(args.exp_id, include_archive=True)
    parts: list[str] = []
    state_text = read_text(exp["path"] / "STATE.md") if exp["has_state"] else "(STATE.md отсутствует)"
    parts.append(f"=== {exp['rel_path']}/STATE.md ===\n{state_text.strip()}")

    # Топ-3 из scoreboard.jsonl (компактная сводка эволюции)
    records = load_scoreboard(exp["path"])
    if records:
        metrics: list[str] = []
        for r in records:
            m = str(r.get("metric") or "")
            if m and m not in metrics:
                metrics.append(m)
        parts.append("\n=== scoreboard.jsonl (топ-3 по метрикам) ===")
        for m in metrics:
            sm = summarize_scoreboard(records, metric=m)
            base_val = float(sm["baseline"]["score"]) if sm["baseline"] else 0.0
            top_items = sm["ranked"][:3]
            line_parts = []
            for idx, r in enumerate(top_items, start=1):
                delta = "" if r is sm["baseline"] else f" ({_format_delta(float(r['score']), base_val, sm['direction'])})"
                line_parts.append(f"#{idx} {r['candidate']}={r['score']}{delta} [{r.get('status','')}]")
            parts.append(f"- {m} ({sm['direction']}): " + " | ".join(line_parts) + f" · отсечено: {sm['pruned']}")

    # Холодные трассы рассуждений — только список имён и заголовков
    r_index = extract_reasoning_index(exp["path"])
    if r_index:
        parts.append("\n=== Трассы reasoning/ (читать точечно) ===")
        parts.extend(r_index)

    if args.full:
        for fname in ("BRIEF.md", "hypotheses.md", "RESULTS.md"):
            fp = exp["path"] / fname
            if fp.exists():
                parts.append(f"\n=== {exp['rel_path']}/{fname} ===\n{read_text(fp).strip()}")
    if args.log:
        lp = exp["path"] / "log.md"
        if lp.exists():
            parts.append(f"\n=== {exp['rel_path']}/log.md ===\n{read_text(lp).strip()}")

    # Релевантные карточки knowledge/ (по явным links + пересечению тегов)
    exp_tags = {t.lower() for t in exp["tags"]}
    exp_links = set(exp["links"])
    related: list[tuple[dict[str, Any], str]] = []
    seen_cards: set[str] = set()
    for card in all_knowledge_cards():
        cid = card["id"].upper()
        card_tags = {t.lower() for t in card["tags"]}
        reason = ""
        if cid in exp_links:
            reason = "link"
        elif exp_tags and (exp_tags & card_tags):
            reason = "tag"
        if reason and cid not in seen_cards:
            seen_cards.add(cid)
            related.append((card, reason))
    if related:
        parts.append("\n=== Релевантные карточки knowledge/ ===")
        for c, reason in related:
            parts.append(f"- [{c['kind']}/{reason}] {c['id']} ({c['rel_path']}): {c['title']} — {c['summary']}")

    out = "\n".join(parts)
    print(out)
    print(f"\n--- [est. ~{estimate_tokens(out)} tok] ---")
    return 0


def _build_reason_template(exp: dict[str, Any], mode: str) -> str:
    state_txt = read_text(exp["path"] / "STATE.md") if exp["has_state"] else ""
    dead_ends = extract_dead_ends_snippet(state_txt)
    records = load_scoreboard(exp["path"])
    champ_line = exp["best"]
    if records:
        sm = summarize_scoreboard(records)
        if sm["champion"]:
            c = sm["champion"]
            champ_line = f"{c['candidate']} = {c['score']} {sm['metric']} ({sm['delta_pct'] or 'baseline'})"
    header = (
        f"# {exp['id']} · {mode.upper()} — {exp['title']}\n\n"
        f"> Дата: {today_str()} · Фаза: `{exp['phase']}` · Глубина: `{exp['compute']}` · Чемпион: `{champ_line}`\n"
        f"> Теги: `[FACT]` измерено · `[CALC]` расчёт · `[HYP]` гипотеза · `[GUESS]` допущение\n\n"
        f"## Не повторять (Dead Ends из STATE.md)\n{dead_ends}\n\n"
    )
    bodies = {
        "cot": (
            "## Цепочка рассуждений (Structured CoT)\n"
            "1. **Цель:** ...\n"
            "2. **Неявные допущения `[GUESS]`:** ...\n"
            "3. **Жёсткие ограничения `[FACT]`:** ...\n"
            "4. **Корень узкого места `[CALC]`:** ...\n"
            "5. **Механизм нового решения `[HYP]`:** ...\n"
            "6. **Проверяемое предсказание и `fail_if`:** ...\n"
        ),
        "plan": (
            "## План и проверка (Plan-and-Verify)\n"
            "| Шаг | Действие | Артефакт | Дешёвый критерий проверки | Статус |\n"
            "| --- | --- | --- | --- | --- |\n"
            "| 1 | | | | todo |\n"
            "| 2 | | | | todo |\n"
            "| 3 | | | | todo |\n"
        ),
        "tot": (
            "## Дерево мыслей (ToT + раннее отсечение)\n"
            + (
                "> Для `L3`-марафона — минимум 5 *принципиально разных* веток. В работу берём ≤ 2, остальные `PRUNED`.\n\n"
                "| Ветка | Принцип (инверсия / ТРИЗ / смена предст. / аналогия / вычитание) | Новизна (1-3) | Выигрыш (1-3) | Дешевизна (1-3) | Итог | Причина отсечения / след. тест |\n"
                "| --- | --- | :---: | :---: | :---: | --- | --- |\n"
                "| B1 | | | | | KEEP | |\n"
                "| B2 | | | | | KEEP | |\n"
                "| B3 | | | | | PRUNED | |\n"
                "| B4 | | | | | PRUNED | |\n"
                "| B5 | | | | | PRUNED | |\n\n"
                if exp["compute"] == "L3"
                else
                "> Минимум 3 *принципиально разных* ветки. В работу берём ≤ 2, остальные `PRUNED`.\n\n"
                "| Ветка | Принцип (инверсия / ТРИЗ / смена предст. / аналогия / вычитание) | Новизна (1-3) | Выигрыш (1-3) | Дешевизна (1-3) | Итог | Причина отсечения / след. тест |\n"
                "| --- | --- | :---: | :---: | :---: | --- | --- |\n"
                "| B1 | | | | | KEEP | |\n"
                "| B2 | | | | | PRUNED | |\n"
                "| B3 | | | | | PRUNED | |\n\n"
            )
            + "## Выбранная ветка (≤ 2) и дешёвый тест\n- ...\n"
        ),
        "got": (
            "## Граф мыслей (GoT — гибридизация топ-веток)\n"
            "- **Родитель A:** _сильный механизм + слабость_\n"
            "- **Родитель B:** _сильный механизм + слабость_\n"
            "- **Гибрид `H_AB` `[HYP]`:** как сочетаем сильные стороны и снимаем слабости.\n"
            "- **Риск сложности:** не тяжелее ли сумма двух решений, чем выигрыш?\n"
            "- **План сравнения:** прогнать `A`, `B`, `H_AB` на одном `eval.py`.\n"
        ),
        "redteam": (
            "## Состязательная критика (Adversarial Red-Team)\n"
            "1. **Контрпример / худший вход:** ...\n"
            "2. **Скрытая цена (память / задержка / токены / поддержка):** ...\n"
            "3. **Честность baseline и метрики (нет ли читинга/утечки?):** ...\n"
            "4. **Самое хрупкое допущение:** ...\n"
            "5. **Проверка атакой `[FACT]` (команда / тест):** ...\n"
            "6. **Вердикт:** `SURVIVED` | `FIX_NEEDED` | `BROKEN`\n"
        ),
        "reflexion": (
            "## Рефлексия после сбоя (Reflexion)\n"
            "1. **Что ожидалось `[HYP]`:** ...\n"
            "2. **Что произошло `[FACT]` и корень причины:** ...\n"
            "3. **Правило на будущее (не повторять / как поймать раньше):** ...\n"
            "4. **Куда перенести:** `STATE.md -> Тупики` / `lab.py promote --kind dead-end`?\n"
        ),
        "panel": (
            "## Панель позиций (Multi-Perspective)\n"
            "| Позиция | Главный аргумент (1–2 строки) | Главный риск | Голос |\n"
            "| --- | --- | --- | --- |\n"
            "| Архитектор (первые принципы) | | | |\n"
            "| Прагматик (цена / MVP) | | | |\n"
            "| Скептик (отказы / edge cases) | | | |\n\n"
            "## Точка разногласия (что именно тестировать)\n- ...\n"
        ),
        "ablation": (
            "## Абляция (вклад каждого компонента победителя)\n"
            "| Вариант | Что отключено | Метрика `[FACT]` | Δ vs чемпион | Вывод (оставить/удалить) |\n"
            "| --- | --- | ---: | ---: | --- |\n"
            "| Полный чемпион | — | | 0% | база |\n"
            "| Без компонента A | A | | | |\n"
            "| Без компонента B | B | | | |\n"
        ),
        "evolve": (
            "## Итерация эволюции (AlphaEvolve-цикл)\n"
            "- **Родитель (чемпион):** _см. `lab.py board`_\n"
            "- **Тип шага:** `mutation` (1 изменение) | `crossover` (скрещивание топ-2)\n"
            "- **Точечное изменение `[HYP]`:** ...\n"
            "- **Ожидаемая Δ метрики:** ...\n"
            "- **Запуск:** `python3 scripts/lab.py eval " + exp["id"] + " --auto-record`\n"
        ),
    }
    return header + bodies[mode]


def cmd_reason(args: argparse.Namespace) -> int:
    exp = find_experiment(args.exp_id, include_archive=False)
    text = _build_reason_template(exp, args.mode)
    if args.save:
        rdir = exp["path"] / "reasoning"
        rdir.mkdir(parents=True, exist_ok=True)
        pattern = re.compile(rf"^{re.escape(args.mode)}-(\d+)\.md$")
        nums = [int(m.group(1)) for fp in rdir.glob(f"{args.mode}-*.md") if (m := pattern.match(fp.name))]
        nxt = max(nums, default=0) + 1
        dest = rdir / f"{args.mode}-{nxt:02d}.md"
        write_text(dest, text)
        print(f"Создана трасса рассуждений: {dest.relative_to(ROOT).as_posix()} (~{estimate_tokens(text)} tok)")
        return 0
    print(text)
    return 0


def cmd_record(args: argparse.Namespace) -> int:
    exp = find_experiment(args.exp_id, include_archive=False)
    entry = append_scoreboard_record(
        exp,
        {
            "candidate": args.candidate,
            "parent": args.parent,
            "metric": args.metric,
            "score": args.score,
            "direction": args.direction,
            "status": args.status,
            "cost": args.cost,
            "epistemic": args.epistemic,
            "note": args.note,
        },
        update_state=not args.no_update_state,
    )
    records = load_scoreboard(exp["path"])
    sm = summarize_scoreboard(records, metric=entry["metric"])
    base_val = float(sm["baseline"]["score"]) if sm["baseline"] else float(entry["score"])
    delta = "" if entry["status"] == "baseline" and sm["baseline"] and sm["baseline"]["iter"] == entry["iter"] else f" ({_format_delta(float(entry['score']), base_val, sm['direction'])})"
    is_champ = sm["champion"] and sm["champion"]["iter"] == entry["iter"]
    crown = " ★ новый чемпион" if is_champ and entry["status"] not in ("prune", "dead_end") else ""
    print(f"Записано #{entry['iter']}: {entry['candidate']} -> {entry['score']} {entry['metric']}{delta} [{entry['status']}/{entry['epistemic']}]{crown}")
    return 0


def cmd_board(args: argparse.Namespace) -> int:
    if args.top <= 0:
        raise SystemExit("Ошибка: --top должен быть > 0.")
    exp = find_experiment(args.exp_id, include_archive=True)
    records = load_scoreboard(exp["path"])
    if not records:
        print(f"В {exp['id']} пока нет записей scoreboard.jsonl (используй `lab.py record` или `lab.py eval --auto-record`).")
        return 0
    metrics = [args.metric] if args.metric else []
    if not metrics:
        for r in records:
            m = str(r.get("metric") or "")
            if m and m not in metrics:
                metrics.append(m)
    for m in metrics:
        sm = summarize_scoreboard(records, metric=m)
        if not sm["ranked"]:
            continue
        base_val = float(sm["baseline"]["score"]) if sm["baseline"] else 0.0
        print(f"=== {exp['id']} · {m} (direction={sm['direction']}, всего={len(sm['ranked'])}, отсечено={sm['pruned']}) ===")
        print(f"{'#':>2s} | {'Кандидат':16s} | {'Score':>10s} | {'Δ vs base':>11s} | {'Родитель':10s} | {'Статус':8s} | {'Тег':5s} | Заметка")
        print("-" * 92)
        for idx, r in enumerate(sm["ranked"][: args.top], start=1):
            delta = "baseline" if r is sm["baseline"] else _format_delta(float(r["score"]), base_val, sm["direction"])
            mark = "★" if r is sm["champion"] else str(idx)
            print(
                f"{mark:>2s} | {_md_cell(r.get('candidate',''),16):16s} | {str(r.get('score','')):>10s} | "
                f"{delta:>11s} | {_md_cell(r.get('parent') or '—',10):10s} | {str(r.get('status','')):8s} | "
                f"{str(r.get('epistemic','')):5s} | {_md_cell(r.get('note',''), 32)}"
            )
    eval_shas = sorted({str(r["eval_sha"]) for r in records if r.get("eval_sha")})
    if len(eval_shas) > 1:
        print(f"WARN: обнаружены разные eval_sha ({', '.join(eval_shas)}) — eval.py менялся между прогонами!")
    if exp["compute"] == "L3":
        win_iters = [int(r.get("iter", idx + 1)) for idx, r in enumerate(records) if r.get("status") == "win"]
        max_iter = max(int(r.get("iter", idx + 1)) for idx, r in enumerate(records))
        if len(records) < 5 or (win_iters and max_iter <= win_iters[0]):
            print(f"Подсказка L3: не останавливайся рано (замеров={len(records)}/5). Проверь готовность: `lab.py gate {exp['id']}`")
    return 0


def cmd_gate(args: argparse.Namespace) -> int:
    """Объективные ворота качества (анти-ленивая проверка перед завершением)."""
    exp = find_experiment(args.exp_id, include_archive=True)
    p = exp["path"]
    compute = exp["compute"] if exp["compute"] in VALID_COMPUTE else "L2"
    default_min = {"L1": 1, "L2": 3, "L3": 5}[compute]
    min_runs = args.min_runs if args.min_runs is not None else default_min

    checks: list[tuple[bool, str, str]] = []  # (passed, label, fix_hint)

    # 1. BRIEF.md заполнен
    brief_fp = p / "BRIEF.md"
    brief_txt = read_text(brief_fp) if brief_fp.exists() else ""
    brief_ok = brief_fp.exists() and "_Какая боль" not in brief_txt and "_Заполнить" not in brief_txt
    checks.append((brief_ok, "BRIEF.md заполнен", f"Заполни {exp['rel_path']}/BRIEF.md (цель, baseline, ограничения)"))

    # 2. ToT трасса (для L2/L3) — проверяем, что это не пустой шаблон
    rdir = p / "reasoning"
    tot_files = sorted(rdir.glob("tot-*.md")) if rdir.exists() else []
    has_tot = any("| B1 | | | | | KEEP | |" not in read_text(fp) for fp in tot_files)
    if compute in ("L2", "L3"):
        checks.append((has_tot, "Трасса ToT заполнена (reasoning/tot-*.md)", f"lab.py reason {exp['id']} --mode tot --save и заполни ветки"))

    # 3. Замороженный оценщик (для L3) — проверяем, что это не нетронутая заглушка
    eval_fp = p / "artifacts" / "eval.py"
    has_eval = eval_fp.exists() and "Заменить заглушку на реальный замер" not in read_text(eval_fp)
    if compute == "L3":
        checks.append((has_eval, "Замороженный оценщик artifacts/eval.py (не заглушка)", f"Замени заглушку в {exp['rel_path']}/artifacts/eval.py (или `lab.py add-eval {exp['id']}`)"))

    # 4. Scoreboard: baseline + минимум замеров + неизменность eval.py между авто-прогонами
    records = load_scoreboard(p)
    has_base = any(r.get("status") == "baseline" for r in records)
    checks.append((has_base, "В scoreboard.jsonl зафиксирован baseline", f"lab.py record {exp['id']} --candidate baseline --status baseline ..."))
    checks.append((len(records) >= min_runs, f"Минимум замеров в scoreboard.jsonl ({len(records)}/{min_runs})", f"Проведи ещё итерации эволюции/тестов через `lab.py eval {exp['id']} --auto-record`"))
    eval_shas = sorted({str(r["eval_sha"]) for r in records if r.get("eval_sha")})
    if eval_shas:
        checks.append((len(eval_shas) == 1, f"Оценщик eval.py не менялся между прогонами ({len(eval_shas)} верс.)", "Внимание: обнаружены разные eval_sha в scoreboard.jsonl — перепрогони все кандидаты на одном замороженном eval.py!"))

    # 5. Анти-лень для L3: после первого win сделана минимум 1 попытка улучшить
    if compute == "L3":
        win_iters = [int(r.get("iter", idx + 1)) for idx, r in enumerate(records) if r.get("status") == "win"]
        if win_iters:
            max_iter = max(int(r.get("iter", idx + 1)) for idx, r in enumerate(records))
            pushed_further = max_iter > win_iters[0]
            checks.append((pushed_further, "После 1-го win сделана ≥1 попытка улучшить", f"Первая победа — чекпоинт, не финиш! Сделай мутацию/GoT после итерации #{win_iters[0]}"))
        else:
            checks.append((len(records) >= min_runs, "Исследованы альтернативы без ранней остановки", f"Зафиксируй результат (win/keep/dead_end) после ≥{min_runs} замеров"))

    # 6. Adversarial Red-Team (для L2/L3) — не пустой шаблон
    rt_files = sorted(rdir.glob("redteam-*.md")) if rdir.exists() else []
    has_redteam = any("**Контрпример / худший вход:** ..." not in read_text(fp) for fp in rt_files)
    if compute in ("L2", "L3"):
        checks.append((has_redteam, "Стресс-критика Red-Team заполнена (reasoning/redteam-*.md)", f"lab.py reason {exp['id']} --mode redteam --save и проверь атакой"))

    # 7. Ablation или Panel (для L3) — не пустой шаблон
    abl_files = sorted(rdir.glob("ablation-*.md")) if rdir.exists() else []
    pan_files = sorted(rdir.glob("panel-*.md")) if rdir.exists() else []
    has_abl = any("| Без компонента A | A | | | |" not in read_text(fp) for fp in abl_files)
    has_pan = any("| Архитектор (первые принципы) | | | |" not in read_text(fp) for fp in pan_files)
    if compute == "L3":
        checks.append((has_abl or has_pan, "Ablation или Panel заполнены (reasoning/ablation-*.md | panel-*.md)", f"lab.py reason {exp['id']} --mode ablation --save и заполни вклад"))

    # 8. RESULTS.md заполнен
    res_fp = p / "RESULTS.md"
    res_ok = res_fp.exists() and "_1–3 строки:" not in read_text(res_fp)
    checks.append((res_ok, "RESULTS.md заполнен без заглушек", f"Оформи итоги и ограничения в {exp['rel_path']}/RESULTS.md"))

    # 9. STATE.md в бюджете (чтобы долгие прогоны не деградировали)
    state_fp = p / "STATE.md"
    state_ok = False
    if state_fp.exists():
        st_txt = read_text(state_fp)
        state_ok = len(st_txt.splitlines()) <= BUDGET_STATE_LINES and estimate_tokens(st_txt) <= BUDGET_STATE_TOKENS
    checks.append((state_ok, f"STATE.md сжат (≤{BUDGET_STATE_LINES} строк / ≤{BUDGET_STATE_TOKENS} tok)", f"Сожми {exp['rel_path']}/STATE.md (подробности перенеси в log.md)"))

    passed_n = sum(1 for ok, _, _ in checks if ok)
    print(f"=== Quality Gate: {exp['id']} (compute={compute}, пройдено {passed_n}/{len(checks)}) ===")
    for ok, label, hint in checks:
        if ok:
            print(f"[PASS] {label}")
        else:
            print(f"[FAIL] {label} -> {hint}")

    if passed_n == len(checks):
        print("GATE OK: исследование прошло ворота качества.")
        return 0
    print(f"GATE OPEN: осталось закрыть {len(checks) - passed_n} п. Не завершай тему раньше времени — продолжай работу.")
    return 1


def _decode_stream(data: str | bytes | None) -> str:
    if data is None:
        return ""
    if isinstance(data, bytes):
        return data.decode("utf-8", errors="replace")
    return data


def _file_sha12(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()[:12]


def cmd_eval(args: argparse.Namespace) -> int:
    if args.timeout <= 0:
        raise SystemExit("Ошибка: --timeout должен быть > 0.")
    exp = find_experiment(args.exp_id, include_archive=False)
    eval_script = exp["path"] / "artifacts" / "eval.py"
    if not eval_script.exists():
        raise SystemExit(f"Ошибка: не найден {eval_script.relative_to(ROOT).as_posix()} (создай: `lab.py add-eval {exp['id']}`).")

    eval_sha = _file_sha12(eval_script)
    SCRATCH_DIR.mkdir(parents=True, exist_ok=True)
    log_path = SCRATCH_DIR / f"{exp['id']}-eval-{now_stamp()}.log"
    try:
        proc = subprocess.run(
            [sys.executable, str(eval_script)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=args.timeout,
        )
    except subprocess.TimeoutExpired as exc:
        out_s = _decode_stream(exc.stdout)
        err_s = _decode_stream(exc.stderr)
        raw = out_s + ("\n--- STDERR ---\n" + err_s if err_s else "")
        write_text(log_path, raw)
        raise SystemExit(f"Таймаут eval.py ({args.timeout}s). Полный лог: {log_path.relative_to(ROOT).as_posix()}") from exc

    raw = proc.stdout + ("\n--- STDERR ---\n" + proc.stderr if proc.stderr else "")
    write_text(log_path, raw)

    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    tail = lines[-10:]
    for ln in tail:
        print(ln)
    if proc.returncode != 0:
        err_tail = [ln for ln in proc.stderr.splitlines() if ln.strip()][-6:]
        for ln in err_tail:
            print(f"STDERR: {ln}")
        print(f"eval.py завершился с кодом {proc.returncode}. Полный лог: {log_path.relative_to(ROOT).as_posix()}")
        return proc.returncode

    lab_results: list[dict[str, Any]] = []
    for ln in lines:
        s_ln = ln.lstrip()
        if s_ln.startswith("LAB_RESULT:"):
            payload = s_ln[len("LAB_RESULT:") :].strip()
            try:
                obj = json.loads(payload)
                if isinstance(obj, dict):
                    lab_results.append(obj)
            except json.JSONDecodeError as exc:
                print(f"WARN: не удалось распарсить LAB_RESULT: {exc}")

    if args.auto_record:
        if not lab_results:
            print("WARN: --auto-record указан, но строки LAB_RESULT: в выводе не найдены.")
        for obj in lab_results:
            required = ("candidate", "metric", "score")
            if not all(k in obj for k in required):
                print(f"WARN: пропущен LAB_RESULT без полей {required}: {obj}")
                continue
            obj = {**obj, "eval_sha": eval_sha}
            entry = append_scoreboard_record(exp, obj, update_state=True)
            print(f"AUTO-RECORD #{entry['iter']}: {entry['candidate']} -> {entry['score']} {entry['metric']} [{entry['status']}] (eval_sha={eval_sha})")

    print(f"Полный лог сохранён в {log_path.relative_to(ROOT).as_posix()} (строк stdout: {len(lines)}, rc=0, eval_sha={eval_sha})")
    return 0


def cmd_find(args: argparse.Namespace) -> int:
    if args.limit <= 0 or args.per_file <= 0:
        raise SystemExit("Ошибка: --limit и --per-file должны быть > 0.")
    q = args.query.strip().lower()
    if not q:
        raise SystemExit("Ошибка: пустой поисковый запрос.")
    roots: list[Path] = [EXPERIMENTS_DIR, KNOWLEDGE_DIR]
    if INBOX_FILE.exists():
        roots.append(INBOX_FILE)
    if args.include_archive:
        roots.append(ARCHIVE_DIR)

    hits: list[str] = []
    for base in roots:
        if not base.exists():
            continue
        files = [base] if base.is_file() else sorted(base.rglob("*"))
        for fp in files:
            if not fp.is_file() or fp.suffix.lower() not in TEXT_EXTENSIONS:
                continue
            rel_parts = fp.relative_to(ROOT).parts
            if any(part in {"tmp", "raw", "__pycache__", "node_modules"} for part in rel_parts):
                continue
            try:
                if fp.stat().st_size > MAX_SEARCH_FILE_BYTES:
                    continue
                content = read_text(fp)
            except OSError:
                continue
            rel = fp.relative_to(ROOT).as_posix()
            file_hits = 0
            for lineno, line in enumerate(content.splitlines(), start=1):
                if q in line.lower():
                    snippet = " ".join(line.strip().split())
                    if len(snippet) > 130:
                        snippet = snippet[:129] + "…"
                    hits.append(f"{rel}:{lineno}: {snippet}")
                    file_hits += 1
                    if len(hits) >= args.limit or file_hits >= args.per_file:
                        break
            if len(hits) >= args.limit:
                break
        if len(hits) >= args.limit:
            break

    if not hits:
        print(f"Ничего не найдено по запросу '{args.query}'.")
        return 0
    for h in hits:
        print(h)
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    exp = find_experiment(args.exp_id, include_archive=True)
    state_file = exp["path"] / "STATE.md"
    if not state_file.exists():
        raise SystemExit(f"Ошибка: отсутствует {state_file}")
    meta, body = parse_frontmatter(read_text(state_file))
    changed = False
    if args.set_status:
        meta["status"] = args.set_status
        changed = True
    if args.phase:
        meta["phase"] = args.phase
        changed = True
    if args.compute:
        meta["compute"] = args.compute
        changed = True
    if args.best is not None:
        meta["best"] = args.best.strip()
        changed = True
    if args.summary is not None:
        meta["summary"] = args.summary.strip()
        changed = True
    if args.tags is not None:
        meta["tags"] = parse_tags(args.tags)
        changed = True
    if args.links is not None:
        meta["links"] = parse_links(args.links)
        changed = True
    if not changed:
        print(f"{exp['id']} | status={exp['status']} | phase={exp['phase']} | compute={exp['compute']} | best={exp['best']} | summary={exp['summary']}")
        return 0

    meta["updated"] = today_str()
    write_text(state_file, render_frontmatter(meta, body, EXP_FM_ORDER))
    toks = write_index()
    print(f"Обновлено {exp['id']}: status={meta.get('status')}, phase={meta.get('phase')}, compute={meta.get('compute', 'L2')} (INDEX.md ~{toks} tok)")
    return 0


def cmd_archive(args: argparse.Namespace) -> int:
    exp = find_experiment(args.exp_id, include_archive=False)
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    dest = ARCHIVE_DIR / exp["path"].name
    if dest.exists():
        raise SystemExit(f"Ошибка: в архиве уже есть {dest.relative_to(ROOT).as_posix()}")

    state_file = exp["path"] / "STATE.md"
    if state_file.exists():
        meta, body = parse_frontmatter(read_text(state_file))
        prev = str(meta.get("status") or "completed")
        if prev != "archived":
            meta["outcome"] = args.outcome or prev
        meta["status"] = "archived"
        meta["updated"] = today_str()
        write_text(state_file, render_frontmatter(meta, body, EXP_FM_ORDER))

    shutil.move(str(exp["path"]), str(dest))
    toks = write_index()
    print(f"Архивировано: {exp['id']} → {dest.relative_to(ROOT).as_posix()} (INDEX.md ~{toks} tok)")
    return 0


def cmd_unarchive(args: argparse.Namespace) -> int:
    exp = find_experiment(args.exp_id, include_archive=True)
    if not exp["archived"]:
        print(f"{exp['id']} уже находится в active experiments/: {exp['rel_path']}")
        return 0
    EXPERIMENTS_DIR.mkdir(parents=True, exist_ok=True)
    dest = EXPERIMENTS_DIR / exp["path"].name
    if dest.exists():
        raise SystemExit(f"Ошибка: в experiments/ уже есть {dest.relative_to(ROOT).as_posix()}")

    state_file = exp["path"] / "STATE.md"
    if state_file.exists():
        meta, body = parse_frontmatter(read_text(state_file))
        meta["status"] = "active"
        meta.pop("outcome", None)
        meta["updated"] = today_str()
        write_text(state_file, render_frontmatter(meta, body, EXP_FM_ORDER))

    shutil.move(str(exp["path"]), str(dest))
    toks = write_index()
    print(f"Возвращено из архива: {exp['id']} → {dest.relative_to(ROOT).as_posix()} (INDEX.md ~{toks} tok)")
    return 0


def cmd_promote(args: argparse.Namespace) -> int:
    exp = find_experiment(args.exp_id, include_archive=True)
    if args.kind == "pattern":
        target_dir, prefix = PATTERNS_DIR, "PAT"
    elif args.kind == "dead-end":
        target_dir, prefix = DEAD_ENDS_DIR, "DE"
    else:
        raise SystemExit("Ошибка: --kind должен быть pattern или dead-end")

    if not KNOWLEDGE_TEMPLATE.exists():
        raise SystemExit(f"Ошибка: не найден шаблон {KNOWLEDGE_TEMPLATE}")

    existing_ids = [c["id"] for c in load_knowledge_cards(target_dir, args.kind)]
    card_id = next_prefixed_id(prefix, existing_ids, start=1)
    slug = slugify(args.slug or args.title)
    target_dir.mkdir(parents=True, exist_ok=True)
    dest = target_dir / f"{card_id}-{slug}.md"
    if dest.exists():
        raise SystemExit(f"Ошибка: файл уже существует: {dest}")

    tags = parse_tags(args.tags) if args.tags else exp["tags"]
    summary = (args.summary or args.title).strip()
    replacements = {
        "{{ID}}": card_id,
        "{{TITLE}}": args.title.strip(),
        "{{KIND}}": args.kind,
        "{{SOURCE}}": exp["rel_path"],
        "{{TAGS}}": _format_scalar(tags),
        "{{DATE}}": today_str(),
        "{{SUMMARY}}": _format_scalar(summary),
    }
    text = read_text(KNOWLEDGE_TEMPLATE)
    for k, v in replacements.items():
        text = text.replace(k, v)
    meta, body = parse_frontmatter(text)
    meta["title"] = args.title.strip()
    meta["tags"] = tags
    meta["summary"] = summary
    text = render_frontmatter(meta, body, CARD_FM_ORDER)
    write_text(dest, text)
    toks = write_index()
    print(f"Создана карточка: {dest.relative_to(ROOT).as_posix()} (INDEX.md ~{toks} tok)")
    return 0


def cmd_inbox(args: argparse.Namespace) -> int:
    idea = " ".join(args.idea.split()).strip()
    if not idea:
        raise SystemExit("Ошибка: текст идеи пуст.")
    if not INBOX_FILE.exists():
        write_text(INBOX_FILE, "# Входящие идеи (`inbox/ideas.md`)\n\n")
    existing = read_text(INBOX_FILE).rstrip("\n")
    write_text(INBOX_FILE, f"{existing}\n- [{today_str()}] {idea}\n")
    write_index()
    print(f"Добавлено в inbox/ideas.md (всего записей: {count_inbox_items()}).")
    return 0


def cmd_tokens(_args: argparse.Namespace) -> int:
    agents_t = estimate_tokens(read_text(AGENTS_FILE)) if AGENTS_FILE.exists() else 0
    index_t = estimate_tokens(read_text(INDEX_FILE)) if INDEX_FILE.exists() else 0
    print(f"Tier 0 (постоянный): AGENTS.md ~{agents_t} tok + INDEX.md ~{index_t} tok = ~{agents_t + index_t} tok")

    exps = [load_experiment(p, False) for p, _ in iter_experiment_dirs(False)]
    if exps:
        print("\nЭксперименты (Tier 1 STATE.md vs Tier 2 все .md в папке + reasoning/):")
        print(f"{'ID':8s} | {'Tier 1':>9s} | {'Tier 2':>9s} | {'reasoning':>10s} | {'Экономия':>8s} | Файлов .md")
        print("-" * 70)
        for e in exps:
            state_fp = e["path"] / "STATE.md"
            t1 = estimate_tokens(read_text(state_fp)) if state_fp.exists() else 0
            md_files = sorted(e["path"].glob("*.md"))
            r_files = sorted((e["path"] / "reasoning").glob("*.md")) if (e["path"] / "reasoning").exists() else []
            t_r = sum(estimate_tokens(read_text(fp)) for fp in r_files)
            t2 = sum(estimate_tokens(read_text(fp)) for fp in md_files) + t_r
            saved = f"-{round((1 - t1 / t2) * 100)}%" if t2 > 0 else "—"
            print(f"{e['id']:8s} | {t1:>5d} tok | {t2:>5d} tok | {t_r:>6d} tok | {saved:>8s} | {len(md_files)}+{len(r_files)}r")

    kb_files = list(PATTERNS_DIR.glob("*.md")) + list(DEAD_ENDS_DIR.glob("*.md"))
    kb_t = sum(estimate_tokens(read_text(fp)) for fp in kb_files)
    print(f"\nБаза знаний (загружается точечно): {len(kb_files)} карточек, ~{kb_t} tok")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    errors: list[str] = []
    warnings: list[str] = []

    if not AGENTS_FILE.exists():
        errors.append("Отсутствует AGENTS.md")
    else:
        txt = read_text(AGENTS_FILE)
        n_lines = len(txt.splitlines())
        n_tok = estimate_tokens(txt)
        if n_lines > BUDGET_AGENTS_LINES:
            warnings.append(f"AGENTS.md превышает бюджет строк: {n_lines} > {BUDGET_AGENTS_LINES}")
        if n_tok > BUDGET_AGENTS_TOKENS:
            warnings.append(f"AGENTS.md превышает бюджет токенов: ~{n_tok} > {BUDGET_AGENTS_TOKENS}")

    expected_index = build_index_content()
    if not INDEX_FILE.exists():
        errors.append("Отсутствует INDEX.md (запусти: python3 scripts/lab.py index)")
    else:
        actual_index = read_text(INDEX_FILE)
        if actual_index != expected_index:
            warnings.append("INDEX.md устарел (запусти: python3 scripts/lab.py index)")
        idx_tok = estimate_tokens(actual_index)
        if idx_tok > BUDGET_INDEX_TOKENS:
            warnings.append(f"INDEX.md стал крупным: ~{idx_tok} > {BUDGET_INDEX_TOKENS} tok (пора архивировать старое)")

    all_exps = [load_experiment(p, arch) for p, arch in iter_experiment_dirs(include_archive=True)]
    all_cards = all_knowledge_cards()
    known_ids = {e["id"].upper() for e in all_exps} | {c["id"].upper() for c in all_cards}

    seen_ids: dict[str, str] = {}
    for exp in all_exps:
        p = exp["path"]
        archived = exp["archived"]
        eid_key = exp["id"].upper()
        if eid_key in seen_ids:
            errors.append(f"Дублируется ID {exp['id']}: {seen_ids[eid_key]} и {exp['rel_path']}")
        else:
            seen_ids[eid_key] = exp["rel_path"]

        for req in REQUIRED_EXP_FILES:
            if not (p / req).exists():
                errors.append(f"{exp['rel_path']}: отсутствует {req}")

        state_fp = p / "STATE.md"
        if state_fp.exists():
            txt = read_text(state_fp)
            meta, _ = parse_frontmatter(txt)
            for key in ("id", "title", "status", "phase", "domain", "updated"):
                if not meta.get(key):
                    errors.append(f"{exp['rel_path']}/STATE.md: нет поля frontmatter '{key}'")
            if meta.get("status") and meta["status"] not in VALID_STATUSES:
                errors.append(f"{exp['rel_path']}/STATE.md: некорректный status='{meta['status']}'")
            if meta.get("phase") and meta["phase"] not in VALID_PHASES:
                errors.append(f"{exp['rel_path']}/STATE.md: некорректная phase='{meta['phase']}'")
            if meta.get("compute") and meta["compute"] not in VALID_COMPUTE:
                errors.append(f"{exp['rel_path']}/STATE.md: некорректный compute='{meta['compute']}' (ожидается L1|L2|L3)")
            for ref in exp["links"]:
                if ref not in known_ids:
                    warnings.append(f"{exp['rel_path']}/STATE.md: битая ссылка в links: '{ref}'")
            if not archived:
                n_lines = len(txt.splitlines())
                n_tok = estimate_tokens(txt)
                if n_lines > BUDGET_STATE_LINES:
                    warnings.append(f"{exp['rel_path']}/STATE.md слишком длинный ({n_lines} > {BUDGET_STATE_LINES} строк) — пора сжать!")
                if n_tok > BUDGET_STATE_TOKENS:
                    warnings.append(f"{exp['rel_path']}/STATE.md ~{n_tok} > {BUDGET_STATE_TOKENS} tok — пора сжать!")

        # Проверка scoreboard.jsonl
        sb = scoreboard_path(p)
        if sb.exists():
            metric_dirs: dict[str, str] = {}
            for lineno, line in enumerate(read_text(sb).splitlines(), start=1):
                s = line.strip()
                if not s:
                    continue
                try:
                    obj = json.loads(s)
                except json.JSONDecodeError as exc:
                    errors.append(f"{exp['rel_path']}/scoreboard.jsonl:{lineno}: битый JSON ({exc})")
                    continue
                if not isinstance(obj, dict):
                    errors.append(f"{exp['rel_path']}/scoreboard.jsonl:{lineno}: ожидается JSON-объект")
                    continue
                for req_k in ("candidate", "metric", "score"):
                    if req_k not in obj:
                        errors.append(f"{exp['rel_path']}/scoreboard.jsonl:{lineno}: нет поля '{req_k}'")
                if "score" in obj:
                    sc = obj["score"]
                    if isinstance(sc, bool) or not isinstance(sc, (int, float)) or not math.isfinite(float(sc)):
                        errors.append(f"{exp['rel_path']}/scoreboard.jsonl:{lineno}: некорректный score={sc!r}")
                if "direction" in obj:
                    d = str(obj["direction"]).lower()
                    if d not in ("lower", "higher"):
                        errors.append(f"{exp['rel_path']}/scoreboard.jsonl:{lineno}: некорректный direction={obj['direction']!r}")
                    elif "metric" in obj:
                        mname = str(obj["metric"])
                        if mname in metric_dirs and metric_dirs[mname] != d:
                            errors.append(f"{exp['rel_path']}/scoreboard.jsonl:{lineno}: конфликт direction для '{mname}' ({metric_dirs[mname]} vs {d})")
                        metric_dirs.setdefault(mname, d)
                if "status" in obj and obj["status"] not in VALID_RECORD_STATUSES:
                    errors.append(f"{exp['rel_path']}/scoreboard.jsonl:{lineno}: некорректный status={obj['status']!r}")
                if "epistemic" in obj and str(obj["epistemic"]).upper() not in VALID_EPISTEMIC:
                    errors.append(f"{exp['rel_path']}/scoreboard.jsonl:{lineno}: некорректный epistemic={obj['epistemic']!r}")

    seen_card_ids: dict[str, str] = {}
    for c in all_cards:
        cid = c["id"].upper()
        if cid in seen_card_ids:
            errors.append(f"Дублируется ID карточки {c['id']}: {seen_card_ids[cid]} и {c['rel_path']}")
        else:
            seen_card_ids[cid] = c["rel_path"]
        meta_c, _ = parse_frontmatter(read_text(c["path"]))
        for req_c in ("id", "title", "kind"):
            if not meta_c.get(req_c):
                errors.append(f"{c['rel_path']}: нет поля frontmatter '{req_c}'")
        if not c["summary"] or c["summary"] == "—":
            warnings.append(f"{c['rel_path']}: пустое поле summary")

    if not errors and not warnings:
        print("OK: структура, бюджеты токенов, scoreboard, links и INDEX.md в порядке.")
        return 0
    for e in errors:
        print(f"ERROR: {e}")
    for w in warnings:
        print(f"WARN:  {w}")
    if errors or (args.strict and warnings):
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="lab.py",
        description="CLI для исследовательской лаборатории Laboratory (v2: рассуждения + эволюция + экономия токенов).",
    )
    sub = p.add_subparsers(dest="command", required=True)

    sp_new = sub.add_parser("new", help="Создать новое исследование из шаблона")
    sp_new.add_argument("title", help="Название темы исследования")
    sp_new.add_argument("--slug", help="Короткий ASCII-идентификатор папки")
    sp_new.add_argument("--domain", default="other", help="Область: code, algorithm, architecture, product, science, process, meta")
    sp_new.add_argument("--compute", default="L3", choices=VALID_COMPUTE, help="Глубина рассуждений (по умолчанию L3 — глубокий марафон)")
    sp_new.add_argument("--tags", default="", help="Теги через запятую")
    sp_new.add_argument("--summary", help="Краткое описание в 1 строку")
    sp_new.add_argument("--with-eval", action="store_true", help="Добавить замороженный оценщик artifacts/eval.py")
    sp_new.set_defaults(func=cmd_new)

    sp_ae = sub.add_parser("add-eval", help="Добавить шаблон замороженного оценщика artifacts/eval.py")
    sp_ae.add_argument("exp_id", help="ID эксперимента")
    sp_ae.add_argument("--force", action="store_true", help="Перезаписать существующий eval.py")
    sp_ae.set_defaults(func=cmd_add_eval)

    sp_list = sub.add_parser("list", help="Компактный список экспериментов")
    sp_list.add_argument("--status", help="Фильтр по статусу")
    sp_list.add_argument("--tag", help="Фильтр по тегу")
    sp_list.add_argument("--include-archive", action="store_true", help="Включить archive/")
    sp_list.set_defaults(func=cmd_list)

    sp_ctx = sub.add_parser("context", help="Собрать компактный контекст (STATE + топ-3 board + knowledge + reasoning-индекс)")
    sp_ctx.add_argument("exp_id", help="ID эксперимента (например, EXP-000 или 0)")
    sp_ctx.add_argument("--full", action="store_true", help="Добавить BRIEF.md, hypotheses.md, RESULTS.md")
    sp_ctx.add_argument("--log", action="store_true", help="Добавить log.md")
    sp_ctx.set_defaults(func=cmd_context)

    sp_rsn = sub.add_parser("reason", help="Сформировать шаблон рассуждений (CoT/ToT/GoT/Red-Team/Reflexion/Panel/Ablation/Evolve)")
    sp_rsn.add_argument("exp_id", help="ID эксперимента")
    sp_rsn.add_argument("--mode", required=True, choices=REASON_MODES, help="Режим рассуждения")
    sp_rsn.add_argument("--save", action="store_true", help="Сохранить в experiments/<id>/reasoning/<mode>-NN.md")
    sp_rsn.set_defaults(func=cmd_reason)

    sp_rec = sub.add_parser("record", help="Записать замер кандидата в scoreboard.jsonl")
    sp_rec.add_argument("exp_id", help="ID эксперимента")
    sp_rec.add_argument("--candidate", required=True, help="Имя кандидата (например, H2a)")
    sp_rec.add_argument("--metric", required=True, help="Название метрики (например, tokens или ms)")
    sp_rec.add_argument("--score", required=True, type=float, help="Числовое значение метрики")
    sp_rec.add_argument("--direction", default=None, choices=("lower", "higher"), help="Что лучше: lower или higher (по умолчанию наследуется от метрики, иначе higher)")
    sp_rec.add_argument("--parent", default="", help="Родительский кандидат (для родословной эволюции)")
    sp_rec.add_argument("--status", default="keep", choices=VALID_RECORD_STATUSES, help="Статус кандидата")
    sp_rec.add_argument("--cost", default="", help="Цена / время / сложность")
    sp_rec.add_argument("--epistemic", default="FACT", choices=VALID_EPISTEMIC, help="Тип уверенности")
    sp_rec.add_argument("--note", default="", help="Короткий комментарий")
    sp_rec.add_argument("--no-update-state", action="store_true", help="Не менять поле best в STATE.md")
    sp_rec.set_defaults(func=cmd_record)

    sp_brd = sub.add_parser("board", help="Показать таблицу рекордов (эволюцию кандидатов) из scoreboard.jsonl")
    sp_brd.add_argument("exp_id", help="ID эксперимента")
    sp_brd.add_argument("--metric", help="Фильтр по метрике")
    sp_brd.add_argument("--top", type=int, default=10, help="Сколько строк показать")
    sp_brd.set_defaults(func=cmd_board)

    sp_gate = sub.add_parser("gate", help="Проверить ворота качества (не остановилось ли исследование слишком рано)")
    sp_gate.add_argument("exp_id", help="ID эксперимента")
    sp_gate.add_argument("--min-runs", type=int, help="Переопределить минимум замеров в scoreboard.jsonl")
    sp_gate.set_defaults(func=cmd_gate)

    sp_ev = sub.add_parser("eval", help="Запустить artifacts/eval.py (полный лог уходит в scratch/)")
    sp_ev.add_argument("exp_id", help="ID эксперимента")
    sp_ev.add_argument("--auto-record", action="store_true", help="Записать строки LAB_RESULT: JSON в scoreboard.jsonl")
    sp_ev.add_argument("--timeout", type=int, default=60, help="Таймаут запуска в секундах")
    sp_ev.set_defaults(func=cmd_eval)

    sp_find = sub.add_parser("find", help="Быстрый поиск строк без чтения всех файлов")
    sp_find.add_argument("query", help="Подстрока для поиска")
    sp_find.add_argument("--include-archive", action="store_true", help="Искать и в archive/")
    sp_find.add_argument("--limit", type=int, default=20, help="Максимум совпадений")
    sp_find.add_argument("--per-file", type=int, default=3, help="Максимум совпадений на один файл (чтобы 1 файл не забил выдачу)")
    sp_find.set_defaults(func=cmd_find)

    sp_status = sub.add_parser("status", help="Обновить метаданные STATE.md и INDEX.md")
    sp_status.add_argument("exp_id", help="ID эксперимента")
    sp_status.add_argument("--set", dest="set_status", choices=VALID_STATUSES, help="Новый статус")
    sp_status.add_argument("--phase", choices=VALID_PHASES, help="Новая фаза")
    sp_status.add_argument("--compute", choices=VALID_COMPUTE, help="Глубина рассуждений L1|L2|L3")
    sp_status.add_argument("--best", help="Лучший измеренный результат")
    sp_status.add_argument("--summary", help="Короткая выжимка (1 строка)")
    sp_status.add_argument("--tags", help="Теги через запятую")
    sp_status.add_argument("--links", help="Связанные ID через запятую (EXP-000,PAT-001)")
    sp_status.set_defaults(func=cmd_status)

    sp_arch = sub.add_parser("archive", help="Перенести эксперимент в archive/")
    sp_arch.add_argument("exp_id", help="ID эксперимента")
    sp_arch.add_argument("--outcome", help="Итоговый исход (например, completed или dead_end)")
    sp_arch.set_defaults(func=cmd_archive)

    sp_unarch = sub.add_parser("unarchive", help="Вернуть эксперимент из archive/ обратно в experiments/")
    sp_unarch.add_argument("exp_id", help="ID эксперимента")
    sp_unarch.set_defaults(func=cmd_unarchive)

    sp_prom = sub.add_parser("promote", help="Вынести паттерн или тупик в knowledge/")
    sp_prom.add_argument("exp_id", help="ID эксперимента-источника")
    sp_prom.add_argument("title", help="Название карточки")
    sp_prom.add_argument("--kind", required=True, choices=("pattern", "dead-end"), help="Тип карточки")
    sp_prom.add_argument("--slug", help="Короткий ASCII-слаг")
    sp_prom.add_argument("--tags", help="Теги через запятую (по умолчанию — теги эксперимента)")
    sp_prom.add_argument("--summary", help="Выжимка в 1 строку")
    sp_prom.set_defaults(func=cmd_promote)

    sp_inbox = sub.add_parser("inbox", help="Записать сырую идею в inbox/ideas.md")
    sp_inbox.add_argument("idea", help="Текст идеи")
    sp_inbox.set_defaults(func=cmd_inbox)

    sp_idx = sub.add_parser("index", help="Пересобрать INDEX.md")
    sp_idx.set_defaults(func=cmd_index)

    sp_tok = sub.add_parser("tokens", help="Отчёт по примерному расходу токенов")
    sp_tok.set_defaults(func=cmd_tokens)

    sp_chk = sub.add_parser("check", help="Проверить структуру, INDEX.md, scoreboard, links и бюджеты")
    sp_chk.add_argument("--strict", action="store_true", help="Возвращать код 1 даже при WARN")
    sp_chk.set_defaults(func=cmd_check)

    return p


def _normalize_argv(argv: list[str]) -> list[str]:
    """Позволяет передавать значения вроде `--best "-42% памяти"` и `--score -3.5` без ошибки argparse."""
    out: list[str] = []
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok in VALUE_FLAGS_ALLOW_DASH and i + 1 < len(argv):
            nxt = argv[i + 1]
            if nxt.startswith("-") and not nxt.startswith("--") and nxt != "-h":
                out.append(f"{tok}={nxt}")
                i += 2
                continue
        out.append(tok)
        i += 1
    return out


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    raw_argv = sys.argv[1:] if argv is None else argv
    args = parser.parse_args(_normalize_argv(raw_argv))
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
