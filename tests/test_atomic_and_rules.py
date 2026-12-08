"""核心原子 I/O、非覆盖发布、术语表、URL ReDoS 免疫与 Windows 命名边界测试。"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT / "app", ROOT / "app" / "desktop", ROOT / "app" / "engine"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from atomic_io import (
    DataCorruptionError,
    atomic_write_json,
    publish_exclusive,
    read_json_safe,
    replace_with_retry,
    sha256_file,
)
from app_config import GlossaryMatcher, load_glossary
from output_files import make_output_path, _safe, _utf16_units
from url_rules import normalize_urls, prose_without_urls


class TestAtomicIoAndPublish(unittest.TestCase):
    def test_concurrent_atomic_writes_and_backup_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "state.json"
            errors = []

            def _writer(i):
                try:
                    for j in range(5):
                        atomic_write_json(target, {"writer": i, "seq": j, "items": list(range(15))}, backup=True, fsync=False)
                except Exception as exc:
                    errors.append(exc)

            threads = [threading.Thread(target=_writer, args=(i,)) for i in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(errors, [])
            loaded = read_json_safe(target, strict=True)
            self.assertIsInstance(loaded, dict)
            self.assertIn("writer", loaded)

            # 主文件损坏 -> 自动回退 .bak
            target.write_text("{corrupted json", encoding="utf-8")
            recovered = read_json_safe(target, use_backup=True, strict=True)
            self.assertIsInstance(recovered, dict)

            # 主文件丢失但 .bak 存在 -> 自动回退 .bak
            target.unlink()
            recovered2 = read_json_safe(target, use_backup=True, strict=True)
            self.assertIsInstance(recovered2, dict)

            # 主备均损坏 -> strict=True 抛 DataCorruptionError
            target.with_name("state.json.bak").write_text("{also broken", encoding="utf-8")
            with self.assertRaises(DataCorruptionError):
                read_json_safe(target, use_backup=True, strict=True)

    def test_replace_with_retry_recovers_from_transient_permission_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "a.tmp"
            dst = Path(tmp) / "a.json"
            src.write_text("ok", encoding="utf-8")
            attempts = {"n": 0}
            real_replace = os.replace

            def flaky_replace(s, d):
                attempts["n"] += 1
                if attempts["n"] < 3:
                    raise PermissionError("simulated AV lock")
                return real_replace(s, d)

            with mock.patch("atomic_io.os.replace", side_effect=flaky_replace):
                replace_with_retry(src, dst, attempts=5)
            self.assertEqual(attempts["n"], 3)
            self.assertEqual(dst.read_text(encoding="utf-8"), "ok")

    def test_publish_exclusive_writes_receipt_only_after_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            existing = Path(tmp) / "final.md"
            receipt = Path(tmp) / "published.json"
            existing.write_text("original content", encoding="utf-8")

            with self.assertRaises(FileExistsError):
                publish_exclusive(existing, "new content", receipt_path=receipt)
            self.assertFalse(receipt.exists())
            self.assertEqual(existing.read_text(encoding="utf-8"), "original content")

            fresh = Path(tmp) / "final-v2.md"
            digest = publish_exclusive(fresh, "fresh content\r\nline 2", receipt_path=receipt)
            self.assertTrue(receipt.is_file())
            self.assertEqual(json.loads(receipt.read_text(encoding="utf-8"))["sha256"], digest)
            self.assertEqual(sha256_file(fresh), digest)
            self.assertEqual(fresh.read_bytes(), b"fresh content\nline 2")


class TestGlossaryUrlsAndNaming(unittest.TestCase):
    def test_glossary_skips_comments_and_matches_fast(self):
        with tempfile.TemporaryDirectory() as tmp:
            tsv = Path(tmp) / "glossary.tsv"
            tsv.write_text(
                "\ufeff# 英文\t中文\n\nstatecraft\t治国术\npolitical ecology\t政治生态学\nstatecraft\t重复忽略\n",
                encoding="utf-8",
            )
            terms = load_glossary(tsv)
            self.assertEqual(terms, [("statecraft", "治国术"), ("political ecology", "政治生态学")])

            matcher = GlossaryMatcher(terms)
            hits = matcher.match_block("Modern Statecraft meets Political Ecology in history.")
            self.assertEqual(dict(hits), {"statecraft": "治国术", "political ecology": "政治生态学"})

            big_terms = [(f"academic term {i}", f"学术术语{i}") for i in range(450)]
            big_matcher = GlossaryMatcher(big_terms)
            sample = "This paragraph discusses academic term 12, academic term 399, and unrelated prose. " * 6
            t0 = time.perf_counter()
            for _ in range(500):
                res = big_matcher.match_block(sample)
            elapsed = time.perf_counter() - t0
            self.assertEqual(len(res), 2)
            self.assertLess(elapsed, 0.5)

    def test_url_rules_redos_immunity(self):
        evil = "a-" * 400 + ".com/" + ("x-y-z." * 200) + "!"
        t0 = time.perf_counter()
        _ = normalize_urls(evil)
        _ = prose_without_urls(evil)
        elapsed = time.perf_counter() - t0
        self.assertLess(elapsed, 0.2)

        cleaned = normalize_urls("See https://exa\u200bmple.com / path / item-1 for details.")
        self.assertIn("https://example.com/path/item-1", cleaned)

    def test_output_files_max_path_and_reserved_names(self):
        self.assertEqual(_safe("CON"), "_CON")
        self.assertEqual(_safe("nul"), "_nul")
        self.assertEqual(_safe("A:B/C?D*E"), "A：B／C？D＊E")

        # 构造极长父目录 + 极长标题，验证总路径 UTF-16 长度不突破 Windows MAX_PATH 留出余量
        deep_dir = Path("D:/" + "学术资料目录/" * 20)
        long_title = "非常长的跨学科政治哲学与社会理论研究论文标题" * 15
        out = make_output_path(
            Path("sample.pdf"),
            deep_dir,
            range_label="pages-1-120",
            kind="bilingual",
            metadata={"author": "Very Long Author Name " * 6, "title": long_title},
        )
        # 保留足够空间给 -未完成.md / -v2 / 临时后缀
        self.assertLessEqual(_utf16_units(str(out)), 255)


if __name__ == "__main__":
    unittest.main()
