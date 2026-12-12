"""桌面 GUI 无头回归冒烟测试：验证主窗、贴图板异步缩略图、文档看板、翻译面板与定时器。"""

from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
_ISOLATED_DATA_DIR = tempfile.mkdtemp(prefix="todo_gui_test_data_")
os.environ["STICKY_TRANSLATOR_DATA_DIR"] = _ISOLATED_DATA_DIR
atexit.register(lambda: shutil.rmtree(_ISOLATED_DATA_DIR, ignore_errors=True))

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT / "app", ROOT / "app" / "desktop", ROOT / "app" / "engine"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from PySide6.QtCore import QBuffer, QEvent, QIODevice, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

import product_paths
from desktop_todo import translation_panel as _tp_mod

product_paths.DATA_ROOT = Path(_ISOLATED_DATA_DIR).resolve()
_tp_mod.STATE = product_paths.DATA_ROOT / "translation"
_tp_mod.PREFERENCES = _tp_mod.STATE / "panel.json"

from desktop_todo.classic_app import ClassicWindow
from desktop_todo.classic_dialogs import ClassicSettings
from desktop_todo.classic_store import ClassicStore
from desktop_todo.motion_engine import SmoothAnimation, frame_clock, is_any_animation_running
from desktop_todo.picture_board import PicturePreview
from desktop_todo.picture_store import PictureStore
from desktop_todo.qt_guard import TimerHost
from desktop_todo.task_monitor import TaskMonitor
from desktop_todo.translation_panel import TranslationPanel, _is_valid_output_dir
from task_store import Tasks


def _png_bytes(w=120, h=60, color="#F7A523"):
    img = QImage(w, h, QImage.Format_ARGB32)
    img.fill(QColor(color))
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


class TestDesktopGuiSmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _pump(self, ms=120):
        import time
        end = time.monotonic() + ms / 1000.0
        while time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)

    def test_row_rules_scale_and_recede(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ClassicStore(tmp)
            for text in ("《读书》", "写笔记", "完成作业"):
                store.save(text)
            win = ClassicWindow(directory=tmp, testing=True)
            try:
                win.show()
                self._pump(40)
                a, b, c = win.cards

                def marks(row, x=78):
                    image = win.grab().toImage()
                    d = image.devicePixelRatio()
                    edge = row.mapTo(win, QPoint(x, row.height()))
                    xx = round(edge.x() * d)
                    start = round(edge.y() * d)
                    bg = image.pixelColor(round((edge.x() - x + 5) * d), start)
                    return sum(image.pixelColor(xx, y) != bg
                               for y in range(start, round((edge.y()+2)*d)))

                for theme in ("暗色", "亮色"):
                    win.set_setting("theme_name", theme)
                    for card in win.cards:
                        card._hover_anim.stop()
                        card._set_hover_t(0)
                    rule_px = max(1, round(win.devicePixelRatioF()))
                    self.assertEqual(marks(a), rule_px)
                    self.assertEqual(marks(a, 16), 0)
                    self.assertEqual(marks(a, a.width()-10), 0)
                    b._set_hover_t(1)
                    self.assertEqual((marks(a), marks(b)), (0, 0))
                    b._set_hover_t(0)
                    self.assertEqual((marks(a), marks(b)), (rule_px, rule_px))
                    win.opacity = 40
                    self.assertEqual(marks(a), 0)
                    win.opacity = 100
            finally:
                win.close()

    def test_delete_target_separate_from_text(self):
        from PySide6.QtGui import QMouseEvent
        with tempfile.TemporaryDirectory() as tmp:
            store = ClassicStore(tmp)
            tid = store.save("【写作】整理笔记和参考文献" * 3)
            store.save("下一条")
            win = ClassicWindow(directory=tmp, testing=True)
            try:
                win.show()
                self._pump(40)
                card = win.cards[0]
                for width in (277, 312, 390):
                    win.resize(width, win.height())
                    self._pump(20)
                    rect = card.delete_rect()
                    self.assertEqual(rect.width(), 22)
                    self.assertEqual(rect.center().y(), card.height()/2)
                    self.assertGreaterEqual(rect.left(), card.text_left + card.doc.textWidth())
                    self.assertGreater(rect.center().y(), card.circle_rect().center().y())
                def click(start, end):
                    for event, point in ((QEvent.MouseButtonPress, start), (QEvent.MouseButtonRelease, end)):
                        mouse = QMouseEvent(event, point, card.mapToGlobal(point), Qt.LeftButton,
                                            Qt.LeftButton if event == QEvent.MouseButtonPress else Qt.NoButton,
                                            Qt.NoModifier)
                        QApplication.sendEvent(card, mouse)
                card._hover_anim.stop()
                card._set_hover_t(0)
                click(rect.center(), rect.center())
                self.assertEqual(len(win.cards), 2)
                self.assertFalse(card.click_timer.isActive())
                card._set_hover_t(1)
                edge = QPointF(rect.left(), rect.center().y())
                click(edge - QPointF(1, 0), edge + QPointF(1, 0))
                click(edge + QPointF(1, 0), edge - QPointF(1, 0))
                self.assertFalse(card.click_timer.isActive())
                self.assertEqual(len(win.cards), 2)
                click(rect.center(), rect.center())
                self.assertEqual(len(win.cards), 1)
                win.undo()
                self.assertEqual(win.cards[0].task['id'], tid)
            finally:
                win.close()

    def test_editorial_wrap_spacing_and_inline_edit(self):
        from desktop_todo.classic_metrics import CARD_GAP, CARD_PADDING_Y

        def line_positions(doc):
            doc.size()
            layout = doc.begin().layout()
            result = []
            for index in range(layout.lineCount()):
                line = layout.lineAt(index)
                end = line.textStart() + line.textLength()
                result.append((end, line.cursorToX(end)[0]))
            return result

        with tempfile.TemporaryDirectory() as tmp:
            store = ClassicStore(tmp)
            text = ("本周计划 Internationalization should stay readable "
                    + "中英混排测试Qt排版" * 3 + "结束\n第二段")
            store.save(text)
            store.save("独立条目")
            win = ClassicWindow(directory=tmp, testing=True)
            try:
                win.show()
                for width in (277, 312, 390):
                    win.resize(width, win.height())
                    self._pump(30)
                    card, short = win.cards
                    lines = line_positions(card.doc)
                    self.assertGreater(len(lines), 1)
                    self.assertEqual(card.doc.defaultTextOption().alignment(), Qt.AlignLeft)
                    layout = card.doc.begin().layout()
                    self.assertTrue(any(layout.lineAt(i).horizontalAdvance() < layout.lineAt(i).width() - 1
                                        for i in range(layout.lineCount() - 1)))
                    self.assertLess(line_positions(short.doc)[0][1], short.doc.textWidth())
                    self.assertEqual(2 * CARD_PADDING_Y + CARD_GAP, 18)
                    # QTextBlockFormat includes leading below the last line. Only ink
                    # and interline spacing belong to the row content height.
                    ink_height = short.doc.size().height() - short.leading
                    self.assertGreaterEqual(short.height() - ink_height, 2 * CARD_PADDING_Y)
                    layout = card.doc.begin().layout()
                    first = layout.lineAt(0)
                    second = layout.lineAt(1)
                    self.assertGreaterEqual(second.y() - first.y(), first.height() + 2)
                    self.assertEqual(short.y() - card.height(), CARD_GAP)
                    height = card.height()
                    card.start_edit()
                    self._pump(30)
                    self.assertEqual(card.editor.toPlainText(), text)
                    self.assertEqual(line_positions(card.editor.document()), lines)
                    self.assertEqual(card.height(), height)
                    card.finish_edit(cancel=True)
            finally:
                win.close()
                self._pump(50)

    def test_typesetting_preserves_plain_text_and_typing_history(self):
        from PySide6.QtGui import QKeyEvent, QTextCursor

        with tempfile.TemporaryDirectory() as tmp:
            text = "【计划】Qt 中文 mixed case / two words，第二段。🌙"
            store = ClassicStore(tmp)
            tid = store.save(text)
            win = ClassicWindow(directory=tmp, testing=True)
            try:
                win.show()
                self._pump(30)
                card = win.cards[0]
                self.assertEqual(card.doc.toPlainText(), text)
                self.assertGreaterEqual(card.text_left, card.circle_rect().right())
                title_h = card.height()
                card.start_edit()
                editor = card.editor
                self.assertFalse(editor.acceptRichText())
                self.assertEqual(editor.toPlainText(), text)
                self.assertFalse(editor.document().isUndoAvailable())
                self.assertEqual(title_h, card.height())
                editor.moveCursor(QTextCursor.End)
                editor.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_Return, Qt.ShiftModifier))
                editor.insertPlainText("新行")
                self._pump(20)
                self.assertGreater(card.height(), title_h)
                self.assertEqual(editor.toPlainText(), text + "\n新行")
                editor.undo()
                editor.undo()
                self._pump(20)
                self.assertEqual(editor.toPlainText(), text)
                self.assertEqual(card.height(), title_h)
                editor.insertPlainText("📘")
                card.finish_edit()
                self.assertEqual(win.store.task(tid)['text'], text + "📘")
                self.assertEqual(win.cards[0].doc.toPlainText(), text + "📘")
            finally:
                win.close()
                self._pump(40)

    def test_task_typography_is_stable_on_repeated_reflow(self):
        from desktop_todo.task_typography import prepare_task_document, layout_task
        from PySide6.QtGui import QTextDocument, QFont

        doc = QTextDocument()
        for text in ("反复调整宽度时中文段落的基线和换行应当完全一致。" * 3,
                     "The notebook contains multiple lines of English words.",
                     "👩‍💻 记录《笔记》中的例子，另存一份。\n人工换行保留",
                     "数字 12345\t保留制表符和空格", "https://example.org/" + "abc" * 42):
            prepare_task_document(doc, QFont("Microsoft YaHei UI", 12), text)
            def measure(width):
                layout_task(doc, width)
                result = []
                b = doc.begin()
                while b.isValid():
                    layout = b.layout()
                    for i in range(layout.lineCount()):
                        line = layout.lineAt(i)
                        self.assertLessEqual(line.horizontalAdvance(), line.width() + 1)
                        result.append((line.textStart(), line.textLength(), line.horizontalAdvance()))
                    b = b.next()
                return result
            first = measure(230)
            measure(192)
            measure(333)
            self.assertEqual(measure(230), first)
            self.assertEqual(doc.toPlainText(), text)
            self.assertFalse(doc.isUndoAvailable())

    def test_long_task_clips_and_returns_to_regular_layout(self):
        with tempfile.TemporaryDirectory() as tmp:
            sample = " ".join(["中英混排测试。Preserve spaces in quoted text."] * 210)
            store = ClassicStore(tmp)
            store.save(sample)
            win = ClassicWindow(directory=tmp, testing=True)
            try:
                win.show()
                self._pump(40)
                card = win.cards[0]
                self.assertGreater(card.height() * card.devicePixelRatioF(), 4096)
                self.assertEqual(card.doc.defaultTextOption().alignment(), Qt.AlignLeft)
                bar = win.todo_scroll.verticalScrollBar()
                for value in (0, bar.maximum() // 2, bar.maximum()):
                    bar.setValue(value)
                    self._pump(20)
                    self.assertFalse(win.grab().isNull())
                    self.assertIsNone(card._text_pixmap)
                bar.setValue(0)
                card.start_edit()
                card.editor.selectAll()
                card.editor.insertPlainText("短文 Qt 12")
                self._pump(20)
                self.assertEqual(card.editor.document().defaultTextOption().alignment(), Qt.AlignLeft)
                self.assertLess(card.height(), 70)
                card.finish_edit(cancel=True)
                self.assertEqual(card.doc.toPlainText(), sample)
            finally:
                win.close()
                self._pump(40)

    def test_editorial_sheet_alpha_and_progress(self):
        from desktop_todo.workspace_tabs import RAIL_WIDTH

        with tempfile.TemporaryDirectory() as tmp:
            store = ClassicStore(tmp)
            store.save("第一条")
            store.toggle(store.save("第二条"))
            win = ClassicWindow(directory=tmp, testing=True)
            try:
                win.show()
                self._pump(50)
                self.assertEqual(win.progress_label.text(), "今日完成 1 / 待办 1")
                self.assertEqual(win.progress_line.fraction, .5)
                for theme in ("亮色", "暗色"):
                    win.set_setting("theme_name", theme)
                    card = win.cards[0]
                    card._hover_anim.stop()
                    for opacity in (100, 60):
                        win.opacity = opacity
                        win.update_alpha_surfaces()
                        for hover, fade in ((0., 1.), (1., 1.), (1., .4), (0., 0.)):
                            card._set_hover_t(hover)
                            card.set_card_opacity(fade)
                            img = win.grab().toImage()
                            scale = img.devicePixelRatio()
                            origin = card.mapTo(win, QPoint())
                            self.assertEqual(img.pixelColor(round(RAIL_WIDTH * scale), 0).alpha(), 0)
                            for x in (0, 1, card.width() - 1):
                                for y in (0, 1, card.height() - 1, card.height()):
                                    pixel = img.pixelColor(round((origin.x() + x) * scale),
                                                           round((origin.y() + y) * scale))
                                    self.assertGreaterEqual(pixel.alpha(), round(255 * opacity / 100) - 1)
            finally:
                win.close()
                self._pump(50)

    def test_timer_host_single_reusable_timer(self):
        w = QWidget()
        host = TimerHost(w)
        fired = []
        t1 = host.after(20, lambda: fired.append("first"))
        host.after_cancel(t1)
        host.after(20, lambda: fired.append("second"))
        self._pump(100)
        self.assertEqual(fired, ["second"])
        w.deleteLater()

    def test_classic_store_and_backup_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ClassicStore(tmp)
            tid1 = store.save("测试待办一")
            tid2 = store.save("测试待办二")
            store.toggle(tid1)
            done, pending = store.daily_summary()
            self.assertEqual((done, pending), (1, 1))
            store.delete(tid2)
            self.assertEqual(len(store.tasks), 1)
            store.undo()
            self.assertEqual(len(store.tasks), 2)

            # 破坏主 todos.json，验证 ClassicStore 自动从 .bak 恢复
            (Path(tmp) / "todos.json").write_text("{broken", encoding="utf-8")
            recovered = ClassicStore(tmp)
            self.assertGreaterEqual(len(recovered.tasks), 1)

    def test_picture_store_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            ps = PictureStore(tmp)
            entry, added = ps.add(_png_bytes(160, 80), ".png", "banner.png")
            self.assertTrue(added)
            self.assertTrue(ps.asset(entry).is_file())
            self.assertTrue(ps.remove(entry["id"]))
            self.assertTrue(ps.undo())
            self.assertEqual(len(ps.entries), 1)
            ps.close()

    def test_output_dir_validation_rejects_empty_string(self):
        self.assertFalse(_is_valid_output_dir(""))
        self.assertFalse(_is_valid_output_dir("   "))
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(_is_valid_output_dir(tmp))
            self.assertFalse(_is_valid_output_dir(str(Path(tmp) / "nonexistent")))

    def test_main_window_render_themes_workspaces_and_async_picture(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 预置数据：2 条待办 + 1 张贴图，验证主窗渲染、切换工作区、异步缩略图与主题切换
            ps = PictureStore(tmp)
            entry, _ = ps.add(_png_bytes(200, 100, "#3E9E63"), ".png", "wide.png")
            ps.close()

            win = ClassicWindow(directory=tmp, testing=True)
            try:
                win.store.save("检查界面渲染与布局")
                win.store.save("验证贴图异步解码不阻塞")
                win.rebuild()
                win.show()
                self._pump(150)

                # 验证窗口和抓图渲染正常
                self.assertGreater(win.width(), 200)
                self.assertGreater(win.height(), 100)
                snap = win.grab()
                self.assertFalse(snap.isNull())

                # 切换亮/暗色主题
                win.set_setting("theme_name", "暗色")
                self._pump(60)
                win.set_setting("theme_name", "亮色")
                self._pump(60)

                # 打开并关闭新建待办与设置弹窗，确认无 UI/布局异常
                win.open_add()
                self._pump(80)
                if win.add_dialog is not None:
                    win.add_dialog.close()
                    self._pump(60)
                win.open_settings()
                self._pump(80)
                if win.settings is not None:
                    win.settings.close()
                    self._pump(60)

                # 展开下方工作区并切到贴图板，验证异步缩略图加载且纵横比准确 (200/100 = 2.0)
                if not win.translation_expanded:
                    win.open_translation()
                self._pump(250)
                win.select_workspace("images")
                self._pump(250)
                pb = win.picture_board
                self.assertIsNotNone(pb)
                item = pb.canvas.entries.get(entry["id"])
                self.assertIsNotNone(item)
                self.assertAlmostEqual(item.aspect, 2.0, places=2)
                # 触发绘制后等待后台解码进缓存
                _ = pb.grab()
                self._pump(250)
                cached = pb.cache.get(entry["id"])
                self.assertIsNotNone(cached)
                self.assertFalse(cached.isNull())

                # 切回翻译工作区并测试范围防抖保存与持久化
                win.select_workspace("translator")
                self._pump(250)
                tp = win.translation_panel
                self.assertIsNotNone(tp)
                tp.save_selected_scope("1-3")
                self.assertTrue(tp._scope_save_timer.isActive())
                self._pump(450)
                self.assertFalse(tp._scope_save_timer.isActive())
                self.assertEqual(tp.preferences.get("selection"), "1-3")
            finally:
                win.close()
                self._pump(120)

    def test_standalone_translation_panel_and_empty_output_guard(self):
        panel = TranslationPanel(embedded=False, polling=False)
        try:
            panel.show()
            self._pump(100)
            snap = panel.grab()
            self.assertFalse(snap.isNull())
            panel.files = [str(ROOT / "README.md")]
            panel.output.setText("")
            panel.submit()
            self.assertIn("保存文件夹", panel.message.text())
        finally:
            panel.shutdown_frontend()
            panel.close()
            self._pump(80)

    def test_picture_board_corrupted_asset_does_not_loop(self):
        with tempfile.TemporaryDirectory() as tmp:
            ps = PictureStore(tmp)
            entry, _ = ps.add(_png_bytes(100, 100), ".png", "bad.png")
            asset_path = ps.asset(entry)
            ps.close()
            # 故意破坏图片内容
            asset_path.write_bytes(b"not a real png")

            win = ClassicWindow(directory=tmp, testing=True)
            try:
                win.show()
                if not win.translation_expanded:
                    win.open_translation()
                win.select_workspace("images")
                self._pump(200)
                pb = win.picture_board
                _ = pb.grab()
                self._pump(250)
                # 损坏图片应缓存为空 QPixmap 而不会无限重派任务
                self.assertIn(entry["id"], pb.cache)
                self.assertTrue(pb.cache[entry["id"]].isNull())
                self.assertNotIn(entry["id"], pb._thumb_in_flight)
            finally:
                win.close()
                self._pump(100)

    def test_smooth_animation_engine_lifecycle_and_safety(self):
        # 1. float + keyframe 插值完整跑完
        seen = []
        done_flag = []
        a = SmoothAnimation()
        a.setDuration(60)
        a.setStartValue(0.0)
        a.setKeyValueAt(0.5, 1.0)
        a.setEndValue(0.0)
        a.valueChanged.connect(seen.append)
        a.finished.connect(lambda: done_flag.append(True))
        a.start()
        self.assertEqual(a.state(), SmoothAnimation.State.Running)
        self._pump(120)
        self.assertEqual(a.state(), SmoothAnimation.State.Stopped)
        self.assertEqual(done_flag, [True])
        self.assertTrue(len(seen) >= 2)
        self.assertAlmostEqual(seen[-1], 0.0, places=4)

        # 2. QPoint 属性动画 + 0ms 立即完成
        box = QWidget()
        box.move(0, 0)
        pos_anim = SmoothAnimation(box, target=box, prop=b"pos")
        pos_anim.setDuration(0)
        pos_anim.setStartValue(QPoint(0, 0))
        pos_anim.setEndValue(QPoint(42, 84))
        pos_done = []
        pos_anim.finished.connect(lambda: pos_done.append(True))
        pos_anim.start()
        self.assertEqual(box.pos(), QPoint(42, 84))
        self.assertEqual(pos_done, [True])

        # 3. 运行中 stop() 绝不发射 finished
        stopped_done = []
        b = SmoothAnimation()
        b.setDuration(200)
        b.finished.connect(lambda: stopped_done.append(True))
        b.start()
        self._pump(25)
        b.stop()
        self._pump(60)
        self.assertEqual(stopped_done, [])

        # 4. 运行中销毁 target/parent 不崩溃，且空闲后自动释放 1ms 系统时钟
        ephemeral = QWidget()
        c = SmoothAnimation(ephemeral, target=ephemeral, prop=b"pos")
        c.setDuration(200)
        c.setStartValue(QPoint(0, 0))
        c.setEndValue(QPoint(100, 100))
        c.start()
        self._pump(20)
        ephemeral.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self._pump(40)
        box.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        # 此时应已安全从全局帧时钟摘除；等待空闲超时释放 winmm 高精度时钟
        self.assertFalse(is_any_animation_running())
        self._pump(750)
        self.assertFalse(frame_clock()._high_res_active)

    def test_eye_reveal_rapid_interrupt_and_hidden_panel_exclusivity(self):
        with tempfile.TemporaryDirectory() as tmp:
            win = ClassicWindow(directory=tmp, testing=True)
            try:
                for i in range(6):
                    win.store.save(f"待办项 {i+1}")
                win.rebuild()
                win.show()
                self._pump(80)
                win._warm_workspaces()
                self._pump(40)

                # 全新启动默认收起功能区且两块面板均严格隐藏
                self.assertFalse(win.translation_expanded)
                self.assertTrue(win.picture_board.isHidden())
                self.assertIsNotNone(win.translation_panel)
                self.assertTrue(win.translation_panel.isHidden())

                # 展开一次后验证仅活动工作区可见，隐藏面板严格 hidden（杜绝双倍绘制/重影）
                win.open_translation()
                self._pump(320)
                self.assertTrue(win.translation_expanded)
                self.assertEqual(win.active_workspace, "images")
                self.assertFalse(win.picture_board.isHidden())
                self.assertTrue(win.translation_panel.isHidden())

                # 连续快速反向打断 5 次展开/收起
                for _ in range(5):
                    win.open_translation()
                    self._pump(35)
                    _ = win.grab()
                # 等最后一次动画完整落位
                self._pump(320)
                self.assertEqual(win.translation_animation.state(), SmoothAnimation.State.Stopped)
                self.assertIsNone(win._visual_height)
                self.assertTrue(win.reveal_surface.isHidden())
                self.assertFalse(win.todo_scroll.isHidden())
                if win.translation_expanded:
                    self.assertFalse(win.picture_board.isHidden())
                    self.assertTrue(win.translation_panel.isHidden())
                else:
                    self.assertTrue(win.picture_board.isHidden())
                    self.assertTrue(win.translation_panel.isHidden())
                snap = win.grab()
                self.assertFalse(snap.isNull())
            finally:
                win.close()
                self._pump(100)

    def test_opacity_slider_font_picker_and_native_fade_delete_undo(self):
        with tempfile.TemporaryDirectory() as tmp:
            win = ClassicWindow(directory=tmp, testing=True)
            try:
                tid1 = win.store.save("透明度与删除淡出验证一")
                win.store.save("透明度与删除淡出验证二")
                win.rebuild()
                win.show()
                self._pump(80)

                # 1. 透明度滑块快速连续拖动（走轻量 update_alpha_surfaces）
                settings = ClassicSettings(win)
                settings.show()
                self._pump(40)
                scroll_key_before = getattr(win, "_scroll_style_key", None)
                for val in (0, 35, 65, 100, 50, 82):
                    settings.change_opacity(val)
                    _ = win.grab()
                self.assertEqual(win.opacity, 82)
                self.assertEqual(getattr(win, "_scroll_style_key", None), scroll_key_before)

                # 2. 字体下拉框打开/推进/关闭（绝不调用每帧 Win32 setMask）
                picker = settings.font_picker
                picker.showPopup()
                self._pump(40)
                self.assertTrue(picker.dropdown.mask().isEmpty())
                for step in (0.25, 0.5, 0.8, 1.0):
                    picker.set_popup_progress(step)
                self._pump(40)
                picker.hidePopup(immediate=True)
                settings.close_immediately()
                self._pump(60)

                # 3. 删除卡片走原生 _card_opacity（无 QGraphicsOpacityEffect），通知条亦无 QGraphicsOpacityEffect
                card = next(c for c in win.cards if c.task["id"] == tid1)
                win.delete_task(tid1)
                self.assertIsNone(card.graphicsEffect())
                self.assertIsNone(win.notice_bar.graphicsEffect())
                self._pump(260)
                self.assertEqual(len(win.cards), 1)
                # 撤销恢复后卡片不透明度回到 1.0
                win.undo()
                self._pump(80)
                self.assertEqual(len(win.cards), 2)
                for c in win.cards:
                    self.assertAlmostEqual(c._card_opacity, 1.0, places=3)
            finally:
                win.close()
                self._pump(100)

    def test_workspace_motion_trash_glow_and_large_picture_preview(self):
        with tempfile.TemporaryDirectory() as tmp:
            ps = PictureStore(tmp)
            entry, _ = ps.add(_png_bytes(160, 120, "#3377AA"), ".png", "sample.png")
            ps.close()

            win = ClassicWindow(directory=tmp, testing=True)
            try:
                win.show()
                self._pump(60)
                if not win.translation_expanded:
                    win.open_translation()
                    self._pump(280)
                win._warm_workspaces()
                self.assertIn("images", win.workspace_motion._snapshot_cache)
                self.assertIn("translator", win.workspace_motion._snapshot_cache)

                # 1. 工作区切换动效全程运行（images -> translator -> images）
                win.workspace_motion.enabled = True
                win.select_workspace("translator")
                self._pump(320)
                self.assertEqual(win.active_workspace, "translator")
                self.assertFalse(win.workspace_motion.running)
                self.assertFalse(win.translation_panel.isHidden())
                self.assertTrue(win.picture_board.isHidden())

                win.select_workspace("images")
                self._pump(320)
                self.assertEqual(win.active_workspace, "images")
                self.assertFalse(win.picture_board.isHidden())
                self.assertTrue(win.translation_panel.isHidden())

                # 2. 画布拖拽 + 顶部垃圾桶柔光 + TrashEdgeSpill 清理
                canvas = win.picture_board.canvas
                canvas.set_document_drag(True)
                canvas.trash_alpha = 1.0
                for step in range(8):
                    pt = QPointF(canvas.viewport().width() / 2.0, 90.0 - step * 10.0)
                    canvas.update_trash_drag(pt, removable=True)
                    canvas.set_trash_proximity(min(1.0, step / 7.0))
                    _ = canvas.viewport().grab()
                canvas.cancel_document_drag(immediate=True)
                self._pump(40)
                self.assertTrue(canvas.trash_spill.isHidden())

                # 3. 3200x2400 超大图高倍缩放平移（验证视口裁剪子图投影）
                big = QPixmap(3200, 2400)
                big.fill(QColor("#1F2A34"))
                painter = QPainter(big)
                painter.setPen(QColor("#F7A523"))
                painter.drawLine(0, 0, 3200, 2400)
                painter.end()

                preview = PicturePreview(win.picture_board, entry["id"])
                preview.pixmap = big
                preview.resize(800, 600)
                preview.show()
                self._pump(60)
                preview.zoom = 4.0
                for ox, oy in ((0, 0), (-500, -350), (600, 450), (-1400, 900)):
                    preview.offset = QPointF(ox, oy)
                    frame = preview.grab()
                    self.assertFalse(frame.isNull())
                preview._finish_close(0)
                self._pump(60)
            finally:
                win.close()
                self._pump(100)

    def test_initial_launch_fits_existing_items_and_expands_downward(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ClassicStore(tmp)
            for i in range(4):
                store.save(f"待办条目 #{i + 1}：验证紧凑启动与向下展开")
            win = ClassicWindow(directory=tmp, testing=True)
            try:
                win.show()
                self._pump(80)
                area = win.screen().availableGeometry()
                # 1. 初次启动默认不展开功能区，高度恰好囊括现有 4 条待办（绝不撑成整栏空白）
                self.assertFalse(win.translation_expanded)
                self.assertAlmostEqual(win.height(), win.natural_body_height(False), delta=2)
                self.assertLess(win.height(), 420)

                # 2. 顶部位置展开：y 纹丝不动，纯向下伸展，现有待办 0 条被遮挡
                top_y = area.top() + 8
                win.move(win.x(), top_y)
                h_before = win.height()
                win.open_translation()
                self._pump(320)
                self.assertTrue(win.translation_expanded)
                self.assertEqual(win.y(), top_y)
                self.assertGreater(win.height(), h_before + 250)
                self.assertGreaterEqual(win.todo_scroll.height(), win.todo_content_height() - 2)

                # 3. 收起功能区：恢复恰好囊括现有待办的紧凑高度
                win.open_translation()
                self._pump(320)
                self.assertFalse(win.translation_expanded)
                self.assertAlmostEqual(win.height(), h_before, delta=2)

                # 4. 贴近屏幕底部展开：空间不足时柔和上移，底边不越界且不遮待办；收起自动复原
                bottom_y = area.bottom() + 1 - win.height() - 10
                win.move(win.x(), bottom_y)
                win.open_translation()
                self._pump(320)
                self.assertLess(win.y(), bottom_y)
                self.assertLessEqual(win.y() + win.height(), area.bottom() + 2)
                self.assertGreaterEqual(win.todo_scroll.height(), win.todo_content_height() - 2)
                win.open_translation()
                self._pump(320)
                self.assertAlmostEqual(win.y(), bottom_y, delta=2)
                self.assertAlmostEqual(win.height(), h_before, delta=2)
            finally:
                win.close()
                self._pump(100)

    def test_reveal_and_workspace_switch_zero_color_darkening(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ClassicStore(tmp)
            for i in range(4):
                store.save(f"半透明零闪深验证 #{i + 1}")
            win = ClassicWindow(directory=tmp, testing=True)
            try:
                win.show()
                self._pump(60)
                for theme_name, op in (("暗色", 46), ("亮色", 50)):
                    win.set_setting("theme_name", theme_name)
                    win.opacity = op
                    win.update_alpha_surfaces()
                    self._pump(40)
                    win._warm_workspaces()
                    if win.translation_expanded:
                        win.open_translation()
                        self._pump(300)

                    dpr = win.devicePixelRatioF()
                    sx, sy_card, sy_gap = round(100 * dpr), round(65 * dpr), round(43 * dpr)
                    img_before = win.grab().toImage()
                    before_card = img_before.pixelColor(sx, sy_card).getRgb()
                    before_gap = img_before.pixelColor(sx, sy_gap).getRgb()

                    win.open_translation()
                    win.set_translation_reveal(0.5)
                    self._pump(20)
                    img_mid = win.grab().toImage()
                    mid_card = img_mid.pixelColor(sx, sy_card).getRgb()
                    mid_gap = img_mid.pixelColor(sx, sy_gap).getRgb()
                    for b, m in zip(before_card, mid_card):
                        self.assertLessEqual(abs(b - m), 1)
                    for b, m in zip(before_gap, mid_gap):
                        self.assertLessEqual(abs(b - m), 1)

                    self._pump(300)
                    img_after = win.grab().toImage()
                    after_card = img_after.pixelColor(sx, sy_card).getRgb()
                    for b, a in zip(before_card, after_card):
                        self.assertLessEqual(abs(b - a), 1)

                    # 检验工作区切换中段也不出现半透明叠底变深
                    win.workspace_motion.enabled = True
                    target = "translator" if win.active_workspace == "images" else "images"
                    win.select_workspace(target)
                    self._pump(20)
                    mid_sw = win.grab().toImage()
                    sw_card = mid_sw.pixelColor(sx, sy_card).getRgb()
                    for b, s in zip(before_card, sw_card):
                        self.assertLessEqual(abs(b - s), 1)
                    self._pump(300)
            finally:
                win.close()
                self._pump(100)

    def test_task_monitor_wal_fingerprint_prevents_self_oscillation(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp) / "translation"
            tdir.mkdir()
            store = Tasks(tdir)
            sample = Path(tmp) / "note.md"
            sample.write_text("# 标题\n\n测试文本。", encoding="utf-8")
            store.submit(sample, output_dir=tmp)

            monitor = TaskMonitor(tdir)
            events = []
            monitor.changed.connect(events.append)
            try:
                monitor.start()
                self._pump(450)
                # 首次读取后不应因 SQLite WAL 自身 -shm/-wal 生命周期触发 100ms 自激循环
                self.assertEqual(len(events), 1)
                self.assertEqual(len(events[0]["tasks"]), 1)

                # 外部真实写入新任务后，指纹变更应迅速触发第二次刷新
                sample2 = Path(tmp) / "note2.md"
                sample2.write_text("# 第二篇\n\n新内容。", encoding="utf-8")
                store.submit(sample2, output_dir=tmp)
                self._pump(450)
                self.assertGreaterEqual(len(events), 2)
                self.assertEqual(len(events[-1]["tasks"]), 2)
            finally:
                monitor.stop()
                self._pump(60)

    def test_eye_trajectory_tabs_sync_and_compact_bottom_padding(self):
        from desktop_todo.classic_metrics import BOTTOM_MARGIN, FOOTER_GAP, LIST_TOP

        with tempfile.TemporaryDirectory() as tmp:
            store = ClassicStore(tmp)
            for i in range(5):
                store.save(f"底部留白与同步动画验证 #{i + 1}")
            win = ClassicWindow(directory=tmp, testing=True)
            try:
                win.show()
                self._pump(60)
                # 1. 收起态底部居中于分隔线与窗口底边框内沿之间；展开态上下等距（6px == 7-1）
                self.assertEqual(BOTTOM_MARGIN, 7)
                self.assertEqual(win.todo_footer.y() + win.todo_footer.height(), win.height() - 1)
                scroll_bottom = win.todo_scroll.mapTo(win, QPoint(0, win.todo_scroll.height())).y()
                self.assertEqual(win.todo_footer.y() - scroll_bottom, FOOTER_GAP)
                last = win.cards[-1]
                win.todo_scroll.verticalScrollBar().setValue(win.todo_scroll.verticalScrollBar().maximum())
                last_bottom = last.mapTo(win, QPoint(0, last.height())).y()
                self.assertGreaterEqual(win.todo_footer.y() - last_bottom, FOOTER_GAP)

                # 2. 展开与收起全程记录小眼睛与侧边栏轨迹
                eye_ys = []
                tab_overhangs = []
                orig_set = win.set_translation_reveal

                def spy(v):
                    res = orig_set(v)
                    vis_h = win._visual_height if win._visual_height is not None else win.height()
                    todo_bot = LIST_TOP + win._reveal_todo_start
                    eye_ys.append((win.translation_eye.y(), todo_bot))
                    tabs = win.workspace_tabs
                    if not tabs.isHidden() and tabs.y() + tabs.height() > vis_h - BOTTOM_MARGIN + 1:
                        tab_overhangs.append((v, tabs.y(), tabs.height(), vis_h))
                    return res

                win.set_translation_reveal = spy
                win.translation_animation.valueChanged.disconnect()
                win.translation_animation.valueChanged.connect(spy)

                win.open_translation()
                self._pump(320)
                self.assertTrue(win.translation_expanded)
                self.assertEqual(win.height() - (win.body.y() + win.picture_board.y() + win.picture_board.height()), BOTTOM_MARGIN)
                self.assertEqual(win.workspace_tabs.height(), win.workspace_tabs.full_height)

                # 3. 精简提示文案为 3 行且使用双空格（无中点分隔符），底部与说明字体均缩小 1 号
                win.select_workspace("translator")
                self._pump(60)
                pb_hints = win.picture_board.canvas.hint_lines()
                tp_hints = win.translation_panel.board.hint_lines()
                self.assertEqual(len(pb_hints), 3)
                self.assertEqual(len(tp_hints), 3)
                self.assertFalse(any("·" in line for line in pb_hints + tp_hints))
                self.assertEqual(win.progress_label.font().pointSize(), max(7, win.font_size - 2))
                self.assertEqual(win.translation_panel.selection.font().pointSize(), max(7, win.font_size - 2))
                self.assertEqual(win.translation_panel.mode.font().pointSize(), max(7, win.font_size - 2))

                # 4. 定稿下拉框弹出列表深浅色主题自适应（与其它下拉框保持一致）
                from desktop_todo.classic_widgets import editorial_palette
                for theme_name in ("暗色", "亮色"):
                    win.set_setting("theme_name", theme_name)
                    self._pump(40)
                    mode_picker = win.translation_panel.mode
                    mode_picker.showPopup()
                    self._pump(40)
                    pal = editorial_palette(theme_name)
                    self.assertEqual(mode_picker.dropdown.border_color.name().lower(), pal["border"].lower())
                    self.assertEqual(
                        mode_picker.dropdown.palette().window().color().name().lower(),
                        pal["surface"].lower(),
                    )
                    mode_picker.hidePopup(immediate=True)
                    self._pump(30)

                win.open_translation()
                self._pump(320)
                self.assertFalse(win.translation_expanded)
                self.assertTrue(win.workspace_tabs.isHidden())

                self.assertTrue(len(eye_ys) >= 4)
                for ey, tb in eye_ys:
                    self.assertGreaterEqual(ey, tb)
                ys_only = [ey for ey, _ in eye_ys]
                # The closed footer now sits below the extra list-to-footer gap.
                self.assertLessEqual(max(ys_only) - min(ys_only), 4 + FOOTER_GAP)
                self.assertEqual(tab_overhangs, [])
            finally:
                win.close()
                self._pump(100)

    def test_editorial_slider_unclipped_circle_and_large_font_dialog_metrics(self):
        with tempfile.TemporaryDirectory() as tmp:
            win = ClassicWindow(directory=tmp, testing=True)
            try:
                win.font_size = 14
                win.theme_name = "暗色"
                win.opacity = 70
                win.rebuild()
                win.show()
                self._pump(60)

                settings = ClassicSettings(win)
                settings.show()
                self._pump(40)

                slider = settings.opacity
                self.assertGreaterEqual(slider.height(), 22)
                for val in (0, 70, 100):
                    slider.setValue(val)
                    self._pump(20)
                    pm = QPixmap(slider.size())
                    pm.fill(Qt.GlobalColor.transparent)
                    slider.render(pm)
                    img = pm.toImage()
                    # 上下左右最外圈 1px 边界必须保持完全透明，确保圆形滑块在任何位置均零边缘裁切
                    for x in range(img.width()):
                        self.assertEqual(img.pixelColor(x, 0).alpha(), 0)
                        self.assertEqual(img.pixelColor(x, img.height() - 1).alpha(), 0)
                    for y in range(img.height()):
                        self.assertEqual(img.pixelColor(0, y).alpha(), 0)
                        self.assertEqual(img.pixelColor(img.width() - 1, y).alpha(), 0)

                # 14pt 下字号刻度尺外框与右侧“加粗”按钮高度严格一致
                size_track = settings.size_buttons[14].parentWidget()
                self.assertEqual(size_track.height(), settings.bold.height())
                settings.close_immediately()

                # 展开功能区后，验证 File Translator / Image Board 标题与小眼睛光学中线对齐且无顶部贴线
                win.open_translation()
                self._pump(320)
                eye_center_in_panel = (win.translation_eye.y() + win.translation_eye.height() / 2.0) - (win.body.y() + win.picture_board.y())
                from desktop_todo.classic_metrics import TRANSLATION_HEADER_HEIGHT
                expected_center = (1.0 + TRANSLATION_HEADER_HEIGHT + 6.0) / 2.0
                self.assertLessEqual(abs(eye_center_in_panel - expected_center), 1.0)
                self.assertGreaterEqual(TRANSLATION_HEADER_HEIGHT, 34)

                win.ensure_translation()
                from desktop_todo.translation_widgets import TranslationSettings
                ts = TranslationSettings(win, win.translation_panel)
                ts.show()
                self._pump(40)
                self.assertGreaterEqual(win.translation_panel.model_card.height(), 48)
                ts.close_immediately()
            finally:
                win.close()
                self._pump(100)


if __name__ == "__main__":
    unittest.main()
