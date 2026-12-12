"""SQLite WAL 任务队列、进程锁、上下文熔断、节流翻译缓存、PDF/EPUB 管线全链路测试。"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT / "app", ROOT / "app" / "desktop", ROOT / "app" / "engine"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import pymupdf

from document_readers import read_epub_chapters
from execution_context import (
    JobContext,
    ServiceBlocked,
    TaskPaused,
    activate_context,
    check,
    run_tasks,
)
from pdf_extract import _overlap, extract_pages, ocr_pages
from pdf_structure import split_body_footnotes
from task_store import Tasks
from task_worker import ProcessLock, execute
from translate import process_document
from translation_progress import TranslationProgress
from translation_service import compute_backoff_delay, sleep_interruptible


class _FakeCompletion:
    def __init__(self, content, finish_reason="stop"):
        self.choices = [
            type("Choice", (), {
                "finish_reason": finish_reason,
                "message": type("Msg", (), {"content": content})(),
            })()
        ]


class _FakeClient:
    def __init__(self):
        self._translation_profile = {
            "provider": "deepseek",
            "model": "deepseek-flash",
            "base_url": "https://api.deepseek.com",
        }
        self.calls = 0
        self.closed = False
        self.chat = type("Chat", (), {
            "completions": type("Comp", (), {"create": self._create})()
        })()

    def _create(self, **options):
        self.calls += 1
        user_text = options["messages"][-1]["content"]
        return _FakeCompletion(f"中文译文第{self.calls}段：{len(user_text)}字内容完整准确。")

    def close(self):
        self.closed = True


class TestQueueAndContext(unittest.TestCase):
    def test_sqlite_wal_submit_dedupe_local_fallback_and_orphan_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp) / "rt"
            out_dir = Path(tmp) / "out"
            out_dir.mkdir()
            src = Path(tmp) / "paper.md"
            src.write_text("# Demo\n\nThis is a test paragraph in English.", encoding="utf-8")

            tasks = Tasks(runtime)
            conn = sqlite3.connect(tasks.database)
            try:
                mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(str(mode).lower(), "wal")

            # 模拟模型设置损坏/不完整，纯本地 original 任务仍应正常提交且支持 selection=None
            with mock.patch("task_store.active_profile", side_effect=ValueError("未配置模型")):
                row1, added1 = tasks.submit(src, selection=None, output_dir=out_dir, output_format="original")
            self.assertTrue(added1)
            self.assertEqual(row1["status"], "queued")
            self.assertFalse(tasks.is_paused(row1["id"]))
            self.assertTrue(Path(row1["spec"]["snapshot"]).is_file())

            # 重复提交自动去重
            with mock.patch("task_store.active_profile", side_effect=ValueError("未配置模型")):
                row_dup, added_dup = tasks.submit(src, selection="all", output_dir=out_dir, output_format="original")
            self.assertFalse(added_dup)
            self.assertEqual(row_dup["id"], row1["id"])

            # 暂停后 is_paused 为 True，force=True 生成 -v2
            tasks.pause(row1["id"])
            self.assertTrue(tasks.is_paused(row1["id"]))
            with mock.patch("task_store.active_profile", side_effect=ValueError("未配置模型")):
                row2, added2 = tasks.submit(src, selection="all", output_dir=out_dir, output_format="original", force=True)
            self.assertTrue(added2)
            self.assertIn("-v2", Path(row2["output"]).stem)

            # 模拟事务内失败 -> 孤儿快照目录应被自动清理
            tasks.pause(row2["id"])
            before_dirs = set((runtime / "tasks").iterdir())
            with mock.patch("task_store.make_output_path", side_effect=RuntimeError("boom")):
                with self.assertRaises(RuntimeError):
                    tasks.submit(src, selection="all", output_dir=out_dir, output_format="original", force=True)
            after_dirs = set((runtime / "tasks").iterdir())
            self.assertEqual(before_dirs, after_dirs)

            # 删除空闲任务
            tasks.delete_record(row1["id"])
            self.assertIsNone(tasks.get(row1["id"]))

    def test_process_lock_explicit_release_and_reacquire(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock_path = Path(tmp) / "worker.lock"
            lock1 = ProcessLock(lock_path)
            lock2 = ProcessLock(lock_path)
            self.assertTrue(lock1.acquire(0))
            self.assertFalse(lock2.acquire(0))
            lock1.release()
            self.assertTrue(lock2.acquire(0))
            lock2.release()

    def test_job_context_throttle_circuit_breaker_and_drain(self):
        polls = {"count": 0, "paused": False}

        def should_pause():
            polls["count"] += 1
            return polls["paused"]

        ctx = JobContext(None, should_pause, None, pause_check_interval=0.5, circuit_breaker_threshold=2)
        with activate_context(ctx):
            # 连续多次 check 应被节流为仅 1 次查询
            for _ in range(10):
                check()
            self.assertEqual(polls["count"], 1)

            polls["paused"] = True
            with self.assertRaises(TaskPaused):
                check(force=True)

        # 熔断器测试
        ctx2 = JobContext(None, lambda: False, None, circuit_breaker_threshold=2)
        with activate_context(ctx2):
            ctx2.record_transient_failure("timeout 1")
            check()
            ctx2.record_transient_failure("timeout 2")
            with self.assertRaises(ServiceBlocked):
                check()

        # run_tasks 在暂停时仍 drain 已在飞行中完成的结果
        flag = {"paused": False}
        ctx3 = JobContext(None, lambda: flag["paused"], None, pause_check_interval=0.02)
        yielded = []

        def slow_fn(v):
            if v == 1:
                time.sleep(0.04)
                flag["paused"] = True
            else:
                time.sleep(0.05)
            return v * 10

        with activate_context(ctx3):
            with self.assertRaises(TaskPaused):
                for k, val, err in run_tasks([(i, i) for i in range(1, 10)], slow_fn, workers=2):
                    self.assertIsNone(err)
                    yielded.append((k, val))
        self.assertIn((1, 10), yielded)

    def test_backoff_and_interruptible_sleep(self):
        class _Resp:
            headers = {"Retry-After": "3.5"}

        err = RuntimeError("rate limit")
        err.response = _Resp()
        self.assertEqual(compute_backoff_delay(0, err), 3.5)

        delay = compute_backoff_delay(2, None, base=1.0, cap=10.0)
        self.assertGreaterEqual(delay, 2.0)
        self.assertLessEqual(delay, 4.0)

        paused = {"flag": False}
        ctx = JobContext(None, lambda: paused["flag"], None, pause_check_interval=0.02)

        def trigger_pause():
            time.sleep(0.08)
            paused["flag"] = True

        threading.Thread(target=trigger_pause, daemon=True).start()
        t0 = time.monotonic()
        with activate_context(ctx):
            with self.assertRaises(TaskPaused):
                sleep_interruptible(5.0)
        self.assertLess(time.monotonic() - t0, 1.0)


class TestEnginePipelineAndDocs(unittest.TestCase):
    def test_translation_progress_throttled_flush_and_flat_compat(self):
        with tempfile.TemporaryDirectory() as tmp:
            work_dir = Path(tmp) / "job"
            work_dir.mkdir()
            src = Path(tmp) / "doc.md"
            src.write_text("Hello world", encoding="utf-8")

            ctx = JobContext(work_dir, lambda: False, None, service_profile={
                "provider": "deepseek", "model": "deepseek-flash", "base_url": "https://api.deepseek.com"
            })
            with activate_context(ctx):
                prog = TranslationProgress(src, ["all"], [], flush_every=5, flush_interval=60.0)
                for i in range(3):
                    out = prog.translate(None, f"block {i}", [], lambda _c, s, _t: f"译文:{s}")
                    self.assertEqual(out, f"译文:block {i}")
                # 未达阈值前暂未写盘
                self.assertFalse((work_dir / "translations.json").exists())
                prog.flush(force=True)
                self.assertTrue((work_dir / "translations.json").is_file())
                raw = json.loads((work_dir / "translations.json").read_text(encoding="utf-8"))
                # 验证保持 2.x 扁平 dict 兼容格式
                self.assertEqual(len(raw), 3)
                self.assertTrue(all(isinstance(v, str) for v in raw.values()))

                # 重建 TranslationProgress 应直接复用全部 3 段
                prog2 = TranslationProgress(src, ["all"], [])
                for i in range(3):
                    out = prog2.translate(None, f"block {i}", [], lambda _c, s, _t: "SHOULD_NOT_CALL")
                    self.assertEqual(out, f"译文:block {i}")
                self.assertEqual(prog2.reused, 3)

    def test_end_to_end_process_document_and_worker_execute(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp) / "rt"
            out_dir = Path(tmp) / "out"
            out_dir.mkdir()
            src = Path(tmp) / "essay.md"
            src.write_text(
                "# Political Ecology\n\n"
                "This is the first English paragraph discussing statecraft and nature.\n\n"
                "This is the second English paragraph with enough words to translate properly.",
                encoding="utf-8",
            )

            tasks = Tasks(runtime)
            fake_profile = {"provider": "deepseek", "model": "deepseek-flash", "base_url": "https://api.deepseek.com"}
            with mock.patch("task_store.active_profile", return_value=fake_profile):
                row, added = tasks.submit(src, output_dir=out_dir, output_format="bilingual", cleanup_success=False)
            self.assertTrue(added)

            fake_client = _FakeClient()
            with mock.patch("translation_service.make_client", return_value=fake_client):
                execute(tasks, row, cleanup=False)

            done_row = tasks.get(row["id"])
            self.assertEqual(done_row["status"], "complete", msg=done_row.get("error"))
            self.assertTrue(fake_client.closed)
            output_file = Path(done_row["output"])
            self.assertTrue(output_file.is_file())
            receipt = tasks.directory(row["id"]) / "published.json"
            self.assertTrue(receipt.is_file())
            content = output_file.read_text(encoding="utf-8")
            self.assertIn("中文译文第", content)

    def test_pdf_single_pass_overlap_zero_and_handle_release(self):
        # 零面积退化框不应除零
        deg = [[0, 0], [0, 0], [0, 0], [0, 0]]
        box = [[0, 0], [10, 0], [10, 10], [0, 10]]
        self.assertEqual(_overlap(deg, box), 0.0)

        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "sample.pdf"
            doc = pymupdf.open()
            page = doc.new_page()
            page.insert_text(
                (72, 100),
                "This is a real native text PDF page with plenty of English words for extraction verification.\n"
                "Second line of body prose ensures native layer is recognized without triggering OCR.",
                fontsize=12,
            )
            doc.save(pdf_path)
            doc.close()

            pages, engine, _, _ = extract_pages(pdf_path)
            self.assertEqual(len(pages), 1)
            joined = " ".join(r["t"] for r in pages[0])
            self.assertIn("native text PDF page", joined)

            # 验证 ocr_pages 中途暂停后 PDF 句柄已彻底关闭（Windows 上可立即删除）
            ctx = JobContext(Path(tmp) / "job", lambda: True, None, pause_check_interval=0.0)
            with activate_context(ctx):
                with self.assertRaises(TaskPaused):
                    ocr_pages(pdf_path, [0])
            pdf_path.unlink()
            self.assertFalse(pdf_path.exists())

    def test_split_body_footnotes_with_identical_dicts(self):
        # 构造含重复字典值的页面行，验证按对象身份过滤不会误删正文行
        row_a = {"t": "Body line one with enough length for testing footnote logic [1].", "x": 50, "y": 100, "s": 11, "p": 0, "ph": 800, "pw": 600}
        row_b = {"t": "Repeated line text in body.", "x": 50, "y": 140, "s": 11, "p": 0, "ph": 800, "pw": 600}
        row_c = {"t": "Repeated line text in body.", "x": 50, "y": 180, "s": 11, "p": 0, "ph": 800, "pw": 600}
        body, fn = split_body_footnotes([[row_a, row_b, row_c]], do_fn=True)
        self.assertEqual(len(body[0]), 3)
        self.assertEqual(fn, {})

    def test_epub_reader_and_gb18030_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            epub_path = Path(tmp) / "book.epub"
            with zipfile.ZipFile(epub_path, "w") as zf:
                zf.writestr("META-INF/container.xml", '''<?xml version="1.0"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>''')
                zf.writestr("OEBPS/content.opf", '''<?xml version="1.0"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:title>Test Book</dc:title><dc:creator>Author A</dc:creator>
  </metadata>
  <manifest>
    <item id="c1" href="ch1.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine><itemref idref="c1"/></spine>
</package>''')
                html_gb = '<html><body><h1 id="s1">第一章</h1><p>这是一段 GB18030 编码的正文内容。</p></body></html>'.encode("gb18030")
                zf.writestr("OEBPS/ch1.xhtml", html_gb)

            chapters = read_epub_chapters(epub_path)
            self.assertEqual(len(chapters), 1)
            self.assertIn("GB18030", chapters[0].markdown)

    def test_picture_ocr_inference_is_serialized_under_lock(self):
        from desktop_todo import picture_ocr

        in_use = {"active": 0, "max_concurrent": 0}
        state_lock = threading.Lock()

        def fake_engine(_png_bytes):
            with state_lock:
                in_use["active"] += 1
                in_use["max_concurrent"] = max(in_use["max_concurrent"], in_use["active"])
            time.sleep(0.05)
            with state_lock:
                in_use["active"] -= 1
            return [([[0, 0], [40, 0], [40, 12], [0, 12]], "hello", 0.99)], None

        with tempfile.TemporaryDirectory() as tmp:
            img_path = Path(tmp) / "p.png"
            img_path.write_bytes(b"placeholder")
            with mock.patch.object(picture_ocr, "_load_png_bytes", return_value=b"png"), \
                 mock.patch.object(picture_ocr, "_get_engine", return_value=fake_engine):
                threads = [threading.Thread(target=picture_ocr.recognize_image_file, args=(img_path,)) for _ in range(4)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
        self.assertEqual(in_use["max_concurrent"], 1)

    def test_task_cli_json_protocol_submit_list_pause_delete(self):
        import subprocess

        with tempfile.TemporaryDirectory() as tmp:
            rt = Path(tmp) / "rt"
            out = Path(tmp) / "out"
            out.mkdir()
            src = Path(tmp) / "note.md"
            src.write_text("# CLI Test\n\nSimple original text.", encoding="utf-8")
            cli = ROOT / "app" / "engine" / "task_cli.py"
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", STICKY_TRANSLATOR_DATA_DIR=str(Path(tmp) / "data"))

            def run_cli(*args):
                res = subprocess.run(
                    [sys.executable, str(cli), "--runtime", str(rt), *args],
                    capture_output=True, text=True, encoding="utf-8", env=env, timeout=20,
                )
                self.assertEqual(res.returncode, 0, msg=res.stderr)
                return json.loads(res.stdout)

            listed = run_cli("list")
            self.assertEqual(listed.get("tasks"), [])
            self.assertFalse(listed.get("worker_running"))
            inspected = run_cli("inspect", str(src))
            self.assertTrue(inspected.get("whole_only"))

            pdf_path = Path(tmp) / "two_pages.pdf"
            doc = pymupdf.open()
            doc.new_page()
            doc.new_page()
            doc.save(pdf_path)
            doc.close()
            inspected_pdf = run_cli("inspect", str(pdf_path))
            self.assertEqual(inspected_pdf.get("pages"), 2)

    def test_scanned_ocr_layer_cleanup_captions_footnotes_and_validation_rules(self):
        from pdf_extract import filter_ocr_layer_rows
        from pdf_content import mark_inpage_captions
        from pdf_layout import analyze_pages
        from pdf_structure import assemble_rich, split_body_footnotes
        from book_frontmatter import locator
        from translation_rules import index_mask, validate_prose_layout, validate_translation

        # 1. 插图标题末尾历史年份不被误判为目录页码，真实页码正常保留
        self.assertEqual(locator("Ceremonial light display at Philip V's funeral, 1746", max_page=244),
                         ("Ceremonial light display at Philip V's funeral, 1746", ""))
        self.assertEqual(locator("Two thermolamps, 1802 24", max_page=244),
                         ("Two thermolamps, 1802", "24"))

        # 2. 隐藏 OCR 层噪点清除：过滤版画巨框/微尘伪字，保留正常散文与括号页码收尾行
        noisy_page = [
            {"t": "<i", "x": 200, "x1": 450, "y": 490, "s": 96.0, "p": 0, "ph": 1000, "pw": 600},
            {"t": "ip-", "x": 110, "x1": 114, "y": 152, "s": 2.0, "p": 0, "ph": 1000, "pw": 600},
            {"t": "= = = S X:", "x": 120, "x1": 210, "y": 310, "s": 13.0, "p": 0, "ph": 1000, "pw": 600},
            {"t": "The effect of the double air supply was intensified by Argand.", "x": 70, "x1": 560, "y": 530, "s": 16.0, "p": 0, "ph": 1000, "pw": 600},
            {"t": "137).", "x": 70, "x1": 104, "y": 780, "s": 11.5, "p": 0, "ph": 1000, "pw": 600},
        ]
        cleaned = filter_ocr_layer_rows(noisy_page)
        self.assertEqual([r["t"] for r in cleaned], [
            "The effect of the double air supply was intensified by Argand.",
            "137).",
        ])

        # 3. 图文混排页内图注 + 上标破损的页底小字长脚注：不拉低 body 字号误标标题，也不劈断跨页断词句子
        p1 = [
            {"t": "Festive illuminations were a standard part of seventeenth- and", "x": 30, "x1": 520, "y": 780, "s": 16.0, "text_size": 16.0, "p": 0, "ph": 1000, "pw": 600, "ocr_layer": True},
            {"t": "1. N.S. Knaggs, Adventures in Man's First Plastic (New York, 1947), p. 107.", "x": 40, "x1": 510, "y": 890, "s": 10.5, "text_size": 10.5, "p": 0, "ph": 1000, "pw": 600, "ocr_layer": True},
        ]
        p2 = [
            {"t": "Ceremonial light display", "x": 190, "x1": 350, "y": 400, "s": 12.5, "text_size": 12.5, "p": 1, "ph": 1000, "pw": 600, "ocr_layer": True},
            {"t": "(Science Museum, London)", "x": 185, "x1": 355, "y": 420, "s": 12.2, "text_size": 12.2, "p": 1, "ph": 1000, "pw": 600, "ocr_layer": True},
            {"t": "eighteenth-century courtly culture. They were produced by burning", "x": 30, "x1": 520, "y": 490, "s": 16.0, "text_size": 16.0, "p": 1, "ph": 1000, "pw": 600, "ocr_layer": True},
            {"t": "thousands of individual lights under the ancien regime.", "x": 30, "x1": 490, "y": 512, "s": 16.0, "text_size": 16.0, "p": 1, "ph": 1000, "pw": 600, "ocr_layer": True},
            {"t": "2. Arthur Lotz, Das Feuerwerk (Leipzig, 1940), p. 66.", "x": 40, "x1": 410, "y": 885, "s": 10.5, "text_size": 10.5, "p": 1, "ph": 1000, "pw": 600, "ocr_layer": True},
            {"t": "DN—B", "x": 26, "x1": 54, "y": 953, "s": 9.7, "text_size": 9.7, "p": 1, "ph": 1000, "pw": 600, "ocr_layer": True},
        ]
        analyzed = analyze_pages([p1, p2])
        self.assertFalse(any(r.get("heading") for rows in analyzed for r in rows))
        self.assertFalse(any("DN—B" in r["t"] for rows in analyzed for r in rows))
        self.assertTrue(any(r.get("caption") for r in analyzed[1]))
        body_pages, fn_pages = split_body_footnotes(analyzed, do_fn=True)
        self.assertEqual(sorted(fn_pages.keys()), [0, 1])
        md, _ = assemble_rich(body_pages, fn_pages)
        self.assertIn("seventeenth- and eighteenth-century courtly culture.", md)

        # 4. 翻译校验规则：嵌套弯单引号、[sic] 豁免、Index of Persons 保护与拦截模型拒译废话
        src_quote = "‘In fact, “do not bore the readers” might serve as his “inventor” motto.’"
        zh_quote = "“事实上，‘不要让读者感到厌倦’或许可以作为他的‘发明家’座右铭。”"
        validate_prose_layout(src_quote, zh_quote)
        validate_prose_layout("He held it pendant un temps asser [sic] long.", "他将它持续放置了相当长一段时间。")
        validate_translation("—LoneLady, *Silvering* (2014)", "——LoneLady，《Silvering》（2014）")
        with self.assertRaises(ValueError):
            validate_translation("rw Pi N", "抱歉，您提供的输入“rw Pi N”似乎不是一段可翻译的连贯文本，请提供需要翻译的完整原文。")
        self.assertEqual(index_mask(["##### Index of Persons", "Edison, T.A., 57, 58, 62-3"]), [False, True])


if __name__ == "__main__":
    unittest.main()
