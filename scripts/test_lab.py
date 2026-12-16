#!/usr/bin/env python3
"""Автотесты для scripts/lab.py (изолированно во временной директории)."""

from __future__ import annotations

import io
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import lab  # noqa: E402


class LabUnitTests(unittest.TestCase):
    def test_frontmatter_roundtrip_with_special_chars(self) -> None:
        meta = {
            "id": "EXP-001",
            "title": 'Кэш: "быстрый" вариант #1',
            "status": "active",
            "compute": "L3",
            "tags": ["ai", "perf", "кэш"],
            "links": ["EXP-000", "PAT-001"],
            "empty_list": [],
            "summary": "Выигрыш: 40%, без потерь",
        }
        body = "# Заголовок\n\nТекст.\n"
        rendered = lab.render_frontmatter(meta, body, lab.EXP_FM_ORDER)
        parsed, parsed_body = lab.parse_frontmatter(rendered)
        self.assertEqual(parsed["id"], meta["id"])
        self.assertEqual(parsed["title"], meta["title"])
        self.assertEqual(parsed["compute"], "L3")
        self.assertEqual(parsed["tags"], meta["tags"])
        self.assertEqual(parsed["links"], meta["links"])
        self.assertEqual(parsed["empty_list"], [])
        self.assertEqual(parsed["summary"], meta["summary"])
        self.assertEqual(parsed_body.strip(), body.strip())

    def test_slugify_cyrillic(self) -> None:
        self.assertEqual(lab.slugify("Быстрый кэш для LLM!"), "bystryy-kesh-dlya-llm")
        self.assertEqual(lab.slugify("!!!"), "topic")

    def test_estimate_tokens_weights_cyrillic_higher(self) -> None:
        self.assertGreater(lab.estimate_tokens("я" * 100), lab.estimate_tokens("a" * 100))
        self.assertEqual(lab.estimate_tokens(""), 0)

    def test_next_prefixed_id_starts_at_001_after_000(self) -> None:
        self.assertEqual(lab.next_prefixed_id("EXP", ["EXP-000"], start=1), "EXP-001")
        self.assertEqual(lab.next_prefixed_id("EXP", ["EXP-000", "EXP-003"], start=1), "EXP-004")
        self.assertEqual(lab.next_prefixed_id("PAT", [], start=1), "PAT-001")


class LabWorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="lab-test-"))
        self.orig_attrs = {
            name: getattr(lab, name)
            for name in (
                "ROOT",
                "EXPERIMENTS_DIR",
                "ARCHIVE_DIR",
                "KNOWLEDGE_DIR",
                "PATTERNS_DIR",
                "DEAD_ENDS_DIR",
                "TEMPLATES_DIR",
                "EXP_TEMPLATE_DIR",
                "KNOWLEDGE_TEMPLATE",
                "EVAL_TEMPLATE",
                "INBOX_FILE",
                "INDEX_FILE",
                "AGENTS_FILE",
                "SCRATCH_DIR",
            )
        }
        repo_root = Path(__file__).resolve().parent.parent
        shutil.copytree(repo_root / "templates", self.tmp / "templates")
        shutil.copy2(repo_root / "AGENTS.md", self.tmp / "AGENTS.md")
        (self.tmp / "experiments").mkdir()
        (self.tmp / "archive").mkdir()
        (self.tmp / "knowledge" / "patterns").mkdir(parents=True)
        (self.tmp / "knowledge" / "dead-ends").mkdir(parents=True)
        (self.tmp / "inbox").mkdir()
        (self.tmp / "inbox" / "ideas.md").write_text("# Inbox\n", encoding="utf-8")
        (self.tmp / "scratch").mkdir()

        lab.ROOT = self.tmp
        lab.EXPERIMENTS_DIR = self.tmp / "experiments"
        lab.ARCHIVE_DIR = self.tmp / "archive"
        lab.KNOWLEDGE_DIR = self.tmp / "knowledge"
        lab.PATTERNS_DIR = self.tmp / "knowledge" / "patterns"
        lab.DEAD_ENDS_DIR = self.tmp / "knowledge" / "dead-ends"
        lab.TEMPLATES_DIR = self.tmp / "templates"
        lab.EXP_TEMPLATE_DIR = self.tmp / "templates" / "experiment"
        lab.KNOWLEDGE_TEMPLATE = self.tmp / "templates" / "knowledge_card.md"
        lab.EVAL_TEMPLATE = self.tmp / "templates" / "eval_harness.py"
        lab.INBOX_FILE = self.tmp / "inbox" / "ideas.md"
        lab.INDEX_FILE = self.tmp / "INDEX.md"
        lab.AGENTS_FILE = self.tmp / "AGENTS.md"
        lab.SCRATCH_DIR = self.tmp / "scratch"

    def tearDown(self) -> None:
        for name, val in self.orig_attrs.items():
            setattr(lab, name, val)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, *argv: str) -> tuple[int, str]:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = lab.main(list(argv))
        return code, buf.getvalue()

    def test_full_lifecycle_v2(self) -> None:
        code, out = self._run(
            "new", "Сжатие логов: вариант А", "--domain", "algorithm", "--compute", "L3",
            "--tags", "logs,compression", "--summary", "Старт", "--with-eval",
        )
        self.assertEqual(code, 0)
        self.assertIn("EXP-001", out)
        exp_dir = self.tmp / "experiments" / "EXP-001-szhatie-logov-variant-a"
        self.assertTrue((exp_dir / "artifacts" / "eval.py").exists())

        # status update with negative --best and --links
        code, out = self._run(
            "status", "EXP-001", "--phase", "prototype", "--compute", "L3",
            "--best", "-35%", "--summary", "Дельта работает",
        )
        self.assertEqual(code, 0)
        self.assertIn("phase=prototype", out)

        # promote pattern (with unrelated tag to verify explicit links!) & dead-end
        code, out = self._run(
            "promote", "EXP-001", "Словарная дельта", "--kind", "pattern",
            "--tags", "unrelated", "--summary", "Компактные ключи",
        )
        self.assertEqual(code, 0)
        self.assertIn("PAT-001", out)

        code, out = self._run(
            "promote", "EXP-001", "Наивный gzip", "--kind", "dead-end",
            "--summary", "Плохо на коротких строках",
        )
        self.assertEqual(code, 0)
        self.assertIn("DE-001", out)

        self._run("status", "EXP-001", "--links", "PAT-001")

        # add a dead end into STATE.md and verify `reason --mode tot --save` injects it
        state_fp = exp_dir / "STATE.md"
        state_fp.write_text(
            state_fp.read_text(encoding="utf-8").replace("_Пока нет._", "Наивный gzip — высокий оверхед."),
            encoding="utf-8",
        )
        code, out = self._run("reason", "EXP-001", "--mode", "tot", "--save")
        self.assertEqual(code, 0)
        tot1 = exp_dir / "reasoning" / "tot-01.md"
        self.assertTrue(tot1.exists())
        self.assertIn("Наивный gzip", tot1.read_text(encoding="utf-8"))

        code, out = self._run("reason", "EXP-001", "--mode", "tot", "--save")
        self.assertEqual(code, 0)
        self.assertTrue((exp_dir / "reasoning" / "tot-02.md").exists())

        # record with negative score + board
        code, out = self._run(
            "record", "EXP-001", "--candidate", "baseline", "--metric", "latency_ms",
            "--score", "100", "--direction", "lower", "--status", "baseline", "--note", "база",
        )
        self.assertEqual(code, 0)
        code, out = self._run(
            "record", "EXP-001", "--candidate", "H2", "--metric", "latency_ms",
            "--score", "40", "--direction", "lower", "--parent", "baseline", "--status", "win", "--note", "быстрее",
        )
        self.assertEqual(code, 0)
        self.assertIn("новый чемпион", out)
        code, out = self._run(
            "record", "EXP-001", "--candidate", "H_bad", "--metric", "latency_ms",
            "--score", "10", "--direction", "lower", "--status", "dead_end", "--note", "теряет данные",
        )
        self.assertEqual(code, 0)
        self.assertNotIn("новый чемпион", out)

        # negative score argument handling
        code, out = self._run(
            "record", "EXP-001", "--candidate", "neg", "--metric", "loss_delta",
            "--score", "-42.5", "--direction", "lower", "--status", "win",
        )
        self.assertEqual(code, 0)
        self.assertIn("-42.5", out)

        code, out = self._run("board", "EXP-001", "--metric", "latency_ms")
        self.assertEqual(code, 0)
        self.assertIn("H2", out)
        self.assertIn("-60.0%", out)

        # eval --auto-record writes raw log to scratch/ and parses LAB_RESULT
        eval_script = exp_dir / "artifacts" / "eval.py"
        eval_script.write_text(
            "import json\n"
            "for i in range(25):\n"
            "    print(f'noisy line {i}')\n"
            "print('LAB_RESULT:', json.dumps({'candidate':'H3-auto','parent':'H2','metric':'latency_ms','score':35,'direction':'lower','status':'win','epistemic':'FACT','note':'авто'}))\n",
            encoding="utf-8",
        )
        code, out = self._run("eval", "EXP-001", "--auto-record")
        self.assertEqual(code, 0)
        self.assertIn("AUTO-RECORD", out)
        self.assertNotIn("noisy line 0", out)
        scratch_logs = list((self.tmp / "scratch").glob("EXP-001-eval-*.log"))
        self.assertEqual(len(scratch_logs), 1)
        self.assertIn("noisy line 0", scratch_logs[0].read_text(encoding="utf-8"))

        # context pulls scoreboard top-3, reasoning index (not body), linked PAT-001 and tag-matched DE-001
        code, out = self._run("context", "EXP-001")
        self.assertEqual(code, 0)
        self.assertIn("scoreboard.jsonl", out)
        self.assertIn("H3-auto", out)
        self.assertIn("reasoning/tot-01.md", out)
        self.assertNotIn("Принцип (инверсия", out)  # body NOT dumped into context!
        self.assertIn("PAT-001", out)
        self.assertIn("link", out)
        self.assertIn("DE-001", out)
        self.assertIn("est. ~", out)

        # inbox + find skips scratch/
        self._run("inbox", "Проверить Bloom-фильтр для дедупликации")
        (self.tmp / "scratch" / "noise.md").write_text("УНИКАЛЬНОЕ_СЛОВО_ШУМ\n", encoding="utf-8")
        _, out = self._run("find", "УНИКАЛЬНОЕ_СЛОВО_ШУМ")
        self.assertIn("Ничего не найдено", out)
        _, out = self._run("find", "Bloom-фильтр")
        self.assertIn("inbox/ideas.md", out)

        # tokens and strict check
        code, out = self._run("tokens")
        self.assertEqual(code, 0)
        self.assertIn("reasoning", out)
        code, out = self._run("check", "--strict")
        self.assertEqual(code, 0, msg=out)

        # archive preserves outcome and excludes from default find
        code, _ = self._run("archive", "EXP-001", "--outcome", "completed")
        self.assertEqual(code, 0)
        _, out = self._run("find", "Дельта работает")
        self.assertIn("Ничего не найдено", out)
        _, out = self._run("find", "Дельта работает", "--include-archive")
        self.assertIn("archive/EXP-001", out)
        code, out = self._run("check", "--strict")
        self.assertEqual(code, 0, msg=out)

        # list shows archive marker and unarchive restores experiment to experiments/
        _, out = self._run("list", "--include-archive")
        self.assertIn("(archive)", out)
        code, out = self._run("unarchive", "EXP-001")
        self.assertEqual(code, 0)
        self.assertTrue((self.tmp / "experiments" / "EXP-001-szhatie-logov-variant-a").exists())
        _, out = self._run("list")
        self.assertIn("active", out)
        self.assertIn("EXP-001", out)

    def test_find_per_file_and_record_validation(self) -> None:
        self._run("new", "Первая тема", "--slug", "one", "--tags", "t1")
        self._run("new", "Вторая тема", "--slug", "two", "--tags", "t2")
        p1 = self.tmp / "experiments" / "EXP-001-one" / "log.md"
        p2 = self.tmp / "experiments" / "EXP-002-two" / "log.md"
        p1.write_text("КЛЮЧ\n" * 10, encoding="utf-8")
        p2.write_text("КЛЮЧ\n", encoding="utf-8")

        _, out = self._run("find", "КЛЮЧ", "--limit", "4", "--per-file", "2")
        self.assertIn("EXP-001-one", out)
        self.assertIn("EXP-002-two", out)

        for bad in ("nan", "inf"):
            with self.assertRaises(SystemExit):
                lab.append_scoreboard_record(
                    lab.find_experiment("EXP-001"),
                    {"candidate": "bad", "metric": "m", "score": bad},
                )
        with self.assertRaises(SystemExit):
            lab.append_scoreboard_record(
                lab.find_experiment("EXP-001"),
                {"candidate": "bad_bool", "metric": "m", "score": True},
            )

        self._run("record", "EXP-001", "--candidate", "base", "--metric", "ms", "--score", "50", "--direction", "lower", "--status", "baseline")
        _, out = self._run("record", "EXP-001", "--candidate", "worse", "--metric", "ms", "--score", "90", "--direction", "lower", "--status", "win")
        self.assertIn("WARN:", out)

        self.assertEqual(lab._decode_stream(b"hello \xd0\xb4\xd0\xb0"), "hello да")
        self.assertEqual(lab._decode_stream(None), "")

    def test_check_catches_stale_index_oversized_state_bad_links_jsonl_and_dup_card(self) -> None:
        self._run("new", "Большой файл", "--slug", "big")
        exp_dir = self.tmp / "experiments" / "EXP-001-big"
        state_fp = exp_dir / "STATE.md"
        txt = state_fp.read_text(encoding="utf-8").replace("compute: L3", "compute: L9").replace("links: []", "links: [EXP-999]")
        state_fp.write_text(txt + ("строка\n" * 130), encoding="utf-8")
        (exp_dir / "scoreboard.jsonl").write_text("{broken json\n", encoding="utf-8")
        (self.tmp / "INDEX.md").write_text("stale\n", encoding="utf-8")

        c_txt = "---\nid: PAT-001\ntitle: Dup\nkind: pattern\nsummary: ok\n---\n"
        (self.tmp / "knowledge" / "patterns" / "PAT-001-a.md").write_text(c_txt, encoding="utf-8")
        (self.tmp / "knowledge" / "patterns" / "PAT-001-b.md").write_text(c_txt, encoding="utf-8")

        code, out = self._run("check", "--strict")
        self.assertEqual(code, 1)
        self.assertIn("INDEX.md устарел", out)
        self.assertIn("слишком длинный", out)
        self.assertIn("compute='L9'", out)
        self.assertIn("EXP-999", out)
        self.assertIn("битый JSON", out)
        self.assertIn("Дублируется ID карточки PAT-001", out)

    def test_quality_gate_blocks_blank_stubs_tampered_eval_and_passes_when_complete(self) -> None:
        self._run("new", "Глубокое исследование", "--slug", "deep", "--with-eval")
        exp_dir = self.tmp / "experiments" / "EXP-001-deep"

        # Свежие пустые шаблоны (даже если файлы созданы!) не должны проходить gate
        self._run("reason", "EXP-001", "--mode", "tot", "--save")
        self._run("reason", "EXP-001", "--mode", "redteam", "--save")
        self._run("reason", "EXP-001", "--mode", "ablation", "--save")
        code, out = self._run("gate", "EXP-001")
        self.assertEqual(code, 1)
        self.assertIn("не заглушка", out)
        self.assertIn("Трасса ToT заполнена", out)
        self.assertIn("Red-Team заполнена", out)
        self.assertIn("Ablation или Panel заполнены", out)

        # Проверка eval_sha (защита от подмены оценщика между прогонами)
        eval_fp = exp_dir / "artifacts" / "eval.py"
        eval_fp.write_text(
            "import json\n"
            "print('LAB_RESULT:', json.dumps({'candidate':'baseline','metric':'ms','score':100,'direction':'lower','status':'baseline'}))\n",
            encoding="utf-8",
        )
        self._run("eval", "EXP-001", "--auto-record")
        eval_fp.write_text(
            "import json\n"
            "print('LAB_RESULT:', json.dumps({'candidate':'H1','metric':'ms','score':50,'direction':'lower','status':'win'}))\n",
            encoding="utf-8",
        )
        self._run("eval", "EXP-001", "--auto-record")
        code, out = self._run("gate", "EXP-001")
        self.assertEqual(code, 1)
        self.assertIn("eval.py не менялся", out)
        self.assertIn("После 1-го win сделана ≥1 попытка улучшить", out)

        # Чистый единый прогон на замороженном eval.py + заполненные трассы -> GATE OK
        (exp_dir / "scoreboard.jsonl").unlink()
        eval_fp.write_text(
            "import json\n"
            "for c, s, st in [('baseline',100,'baseline'),('H1',70,'win'),('H2',55,'win'),('H3',62,'prune'),('H4',52,'win')]:\n"
            "    print('LAB_RESULT:', json.dumps({'candidate':c,'metric':'ms','score':s,'direction':'lower','status':st}))\n",
            encoding="utf-8",
        )
        self._run("eval", "EXP-001", "--auto-record")
        (exp_dir / "BRIEF.md").write_text("# BRIEF\nЦель: снизить задержку.\n", encoding="utf-8")
        (exp_dir / "RESULTS.md").write_text("# RESULTS\nВердикт: H4 быстрее baseline на 48%.\n", encoding="utf-8")
        (exp_dir / "reasoning" / "tot-01.md").write_text("# ToT\n| B1 | инверсия | 3 | 3 | 3 | KEEP | тест |\n", encoding="utf-8")
        (exp_dir / "reasoning" / "redteam-01.md").write_text("# RT\n1. **Контрпример / худший вход:** пустой массив — ок.\n", encoding="utf-8")
        (exp_dir / "reasoning" / "ablation-01.md").write_text("# ABL\n| Без A | A | 65 | +25% | оставить A |\n", encoding="utf-8")

        code, out = self._run("gate", "EXP-001")
        self.assertEqual(code, 0, msg=out)
        self.assertIn("GATE OK", out)

    def test_edge_cases_crlf_direction_inheritance_and_bounds(self) -> None:
        # CRLF frontmatter
        meta, body = lab.parse_frontmatter("---\r\nid: EXP-007\r\ntitle: Test\r\n---\r\n\r\nBody\r\n")
        self.assertEqual(meta["id"], "EXP-007")
        self.assertEqual(body.strip(), "Body")

        # blank title / non-positive guards
        with self.assertRaises(SystemExit):
            self._run("new", "   ")
        self._run("new", "Крайние случаи", "--slug", "edge", "--compute", "L3")
        with self.assertRaises(SystemExit):
            self._run("find", "test", "--limit", "0")
        with self.assertRaises(SystemExit):
            self._run("board", "EXP-001", "--top", "0")
        with self.assertRaises(SystemExit):
            self._run("eval", "EXP-001", "--timeout", "0")

        # L3 ToT emits 5 branches (B1..B5); L2 emits 3 (B1..B3)
        _, tot_l3 = self._run("reason", "EXP-001", "--mode", "tot")
        self.assertIn("| B5 |", tot_l3)
        self._run("status", "EXP-001", "--compute", "L2")
        _, tot_l2 = self._run("reason", "EXP-001", "--mode", "tot")
        self.assertNotIn("| B5 |", tot_l2)

        # direction inheritance when omitted + conflict error when explicitly flipped
        self._run("record", "EXP-001", "--candidate", "base", "--metric", "lat", "--score", "100", "--direction", "lower", "--status", "baseline")
        code, out = self._run("record", "EXP-001", "--candidate", "mut", "--metric", "lat", "--score", "60", "--status", "win")
        self.assertEqual(code, 0)
        self.assertIn("новый чемпион", out)
        with self.assertRaises(SystemExit):
            self._run("record", "EXP-001", "--candidate", "flip", "--metric", "lat", "--score", "200", "--direction", "higher")

        # LAB_RESULT with leading spaces
        eval_fp = self.tmp / "experiments" / "EXP-001-edge" / "artifacts" / "eval.py"
        eval_fp.parent.mkdir(parents=True, exist_ok=True)
        eval_fp.write_text(
            "import json\nprint('  LAB_RESULT:', json.dumps({'candidate':'indented','metric':'lat','score':50,'direction':'lower','status':'win'}))\n",
            encoding="utf-8",
        )
        code, out = self._run("eval", "EXP-001", "--auto-record")
        self.assertEqual(code, 0)
        self.assertIn("AUTO-RECORD", out)

        # check catches bad score/direction/status/epistemic in scoreboard.jsonl
        sb_fp = self.tmp / "experiments" / "EXP-001-edge" / "scoreboard.jsonl"
        sb_fp.write_text(
            '{"iter":1,"candidate":"a","metric":"m","score":true,"direction":"sideways","status":"bogus","epistemic":"NOPE"}\n',
            encoding="utf-8",
        )
        code, out = self._run("check", "--strict")
        self.assertEqual(code, 1)
        self.assertIn("некорректный score", out)
        self.assertIn("некорректный direction", out)
        self.assertIn("некорректный status", out)
        self.assertIn("некорректный epistemic", out)


if __name__ == "__main__":
    unittest.main()
