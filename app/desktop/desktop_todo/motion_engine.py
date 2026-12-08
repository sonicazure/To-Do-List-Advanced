"""高刷新率帧同步动画引擎（单一共享 PreciseTimer + 按需 Windows 1ms 计时器 + perf_counter 无漂移插值）。

彻底解决 Windows 下 Qt 默认 QVariantAnimation / QPropertyAnimation 的两大物理卡顿根因：
1. 默认 16ms 定时器撞上 Windows 15.625ms 系统时钟节拍导致掉帧成 32 FPS 与剧烈帧间隔抖动；
2. 多个并发动画各自独立定时、错拍触发 UpdateLayeredWindow，在高分屏半透明窗口上产生多倍软件合成开销。

本引擎将所有并发动画合并到同一高精度帧循环，按显示器原生刷新率（60~240Hz）驱动，
仅在动画活跃期通过 winmm.timeBeginPeriod(1) 申请 1ms 精度，空闲 600ms 后自动释放以零额外功耗。
"""

from __future__ import annotations

import ctypes
import sys
import time
from typing import Any

from PySide6.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QObject,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QTimer,
    Qt,
    Signal,
)
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid

_IS_WIN = sys.platform.startswith("win")
_WINMM = None
if _IS_WIN:
    try:
        _WINMM = ctypes.WinDLL("winmm")
    except OSError:
        _WINMM = None


def _screen_interval_ms() -> int:
    """根据当前屏幕原生刷新率计算稳定的高精度帧间隔（4ms~16ms）。"""
    app = QApplication.instance()
    hz = 60.0
    if app is not None:
        try:
            screens = app.screens()
            if screens:
                detected = max(float(s.refreshRate() or 60.0) for s in screens)
                if 50.0 <= detected <= 360.0:
                    hz = detected
        except Exception:
            pass
    # 高刷屏直接贴合原生帧间隔；60Hz 屏使用 8ms 双倍相位采样（仅在数值真变化时重绘），
    # 彻底避免自由振荡定时器与 DWM 16.67ms VSync 撞相位造成 30fps 掉拍。
    if hz <= 75.0:
        return 8
    return max(4, min(12, int(1000.0 / min(240.0, hz))))


def _interpolate(start: Any, end: Any, t: float) -> Any:
    if isinstance(start, QPoint) and isinstance(end, QPoint):
        return QPoint(
            round(start.x() + (end.x() - start.x()) * t),
            round(start.y() + (end.y() - start.y()) * t),
        )
    if isinstance(start, QPointF) and isinstance(end, QPointF):
        return QPointF(
            start.x() + (end.x() - start.x()) * t,
            start.y() + (end.y() - start.y()) * t,
        )
    if isinstance(start, QRect) and isinstance(end, QRect):
        return QRect(
            round(start.x() + (end.x() - start.x()) * t),
            round(start.y() + (end.y() - start.y()) * t),
            round(start.width() + (end.width() - start.width()) * t),
            round(start.height() + (end.height() - start.height()) * t),
        )
    if isinstance(start, QRectF) and isinstance(end, QRectF):
        return QRectF(
            start.x() + (end.x() - start.x()) * t,
            start.y() + (end.y() - start.y()) * t,
            start.width() + (end.width() - start.width()) * t,
            start.height() + (end.height() - start.height()) * t,
        )
    return float(start) + (float(end) - float(start)) * t


class _FrameClock(QObject):
    """全局共享高刷动画时钟：同帧批量驱动全部活跃动画，空闲自动释放 1ms 系统时钟。"""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._active: list[SmoothAnimation] = []
        self._high_res_active = False
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._tick)

        self._release_timer = QTimer(self)
        self._release_timer.setSingleShot(True)
        self._release_timer.setInterval(600)
        self._release_timer.timeout.connect(self._end_high_res)

        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.shutdown)

    def _begin_high_res(self) -> None:
        self._release_timer.stop()
        if _WINMM is not None and not self._high_res_active:
            try:
                _WINMM.timeBeginPeriod(1)
                self._high_res_active = True
            except Exception:
                pass

    def _end_high_res(self) -> None:
        if _WINMM is not None and self._high_res_active:
            try:
                _WINMM.timeEndPeriod(1)
            except Exception:
                pass
            self._high_res_active = False

    def shutdown(self) -> None:
        self._timer.stop()
        self._release_timer.stop()
        self._active.clear()
        self._end_high_res()

    def register(self, anim: SmoothAnimation) -> None:
        if anim not in self._active:
            self._active.append(anim)
        if not self._timer.isActive():
            self._begin_high_res()
            self._timer.setInterval(_screen_interval_ms())
            self._timer.start()

    def unregister(self, anim: SmoothAnimation) -> None:
        try:
            self._active.remove(anim)
        except ValueError:
            pass
        if not self._active and self._timer.isActive():
            self._timer.stop()
            self._release_timer.start()

    @property
    def has_active(self) -> bool:
        return bool(self._active)

    def _tick(self) -> None:
        if not self._active:
            self._timer.stop()
            self._release_timer.start()
            return
        now = time.perf_counter()
        # 复制快照，允许动画回调在 tick 中安全启停或销毁其他动画
        stale: list[SmoothAnimation] = []
        for anim in list(self._active):
            if not isValid(anim):
                stale.append(anim)
                continue
            if anim._running:
                anim._advance(now)
        for anim in stale:
            self.unregister(anim)


_CLOCK: _FrameClock | None = None


def frame_clock() -> _FrameClock:
    global _CLOCK
    if _CLOCK is None or not isValid(_CLOCK):
        app = QApplication.instance()
        _CLOCK = _FrameClock(app)
    return _CLOCK


def is_any_animation_running() -> bool:
    return _CLOCK is not None and isValid(_CLOCK) and _CLOCK.has_active


class SmoothAnimation(QObject):
    """与 QVariantAnimation / QPropertyAnimation 高度兼容的高刷帧同步动画。"""

    State = QAbstractAnimation.State
    valueChanged = Signal(object)
    finished = Signal()

    def __init__(self, parent: QObject | None = None, *, target: QObject | None = None, prop: str | bytes | None = None) -> None:
        super().__init__(parent)
        self._target = target
        self._prop = prop.decode("ascii") if isinstance(prop, bytes) else prop
        self._duration_ms: int = 200
        self._easing = QEasingCurve(QEasingCurve.Type.OutCubic)
        self._start_val: Any = 0.0
        self._end_val: Any = 1.0
        self._keyframes: list[tuple[float, Any]] = []
        self._current_val: Any = 0.0
        self._running = False
        self._generation: int = 0
        self._start_time: float = 0.0
        self._elapsed_offset: float = 0.0
        self._last_emitted: Any = None

    def state(self) -> QAbstractAnimation.State:
        return QAbstractAnimation.State.Running if self._running else QAbstractAnimation.State.Stopped

    def duration(self) -> int:
        return self._duration_ms

    def setDuration(self, ms: int) -> None:
        self._duration_ms = max(0, int(ms))

    def setEasingCurve(self, curve: QEasingCurve | QEasingCurve.Type) -> None:
        self._easing = curve if isinstance(curve, QEasingCurve) else QEasingCurve(curve)

    def startValue(self) -> Any:
        return self._start_val

    def setStartValue(self, value: Any) -> None:
        self._start_val = value

    def endValue(self) -> Any:
        return self._end_val

    def setEndValue(self, value: Any) -> None:
        self._end_val = value

    def setKeyValueAt(self, step: float, value: Any) -> None:
        step = max(0.0, min(1.0, float(step)))
        self._keyframes = [(s, v) for s, v in self._keyframes if abs(s - step) > 1e-6]
        self._keyframes.append((step, value))
        self._keyframes.sort(key=lambda pair: pair[0])

    def setCurrentTime(self, ms: int) -> None:
        self._elapsed_offset = max(0.0, float(ms)) / 1000.0

    def currentValue(self) -> Any:
        return self._current_val

    def _sample(self, raw_t: float) -> Any:
        eased = float(self._easing.valueForProgress(raw_t))
        if not self._keyframes:
            return _interpolate(self._start_val, self._end_val, eased)
        points = [(0.0, self._start_val), *self._keyframes, (1.0, self._end_val)]
        # 去重相同 step，保留显式 keyframe
        dedup: list[tuple[float, Any]] = []
        for s, v in sorted(points, key=lambda pair: pair[0]):
            if dedup and abs(dedup[-1][0] - s) < 1e-6:
                dedup[-1] = (s, v)
            else:
                dedup.append((s, v))
        for (s0, v0), (s1, v1) in zip(dedup, dedup[1:]):
            if eased <= s1 or s1 >= 1.0:
                span = max(1e-9, s1 - s0)
                local_t = max(0.0, min(1.0, (eased - s0) / span))
                return _interpolate(v0, v1, local_t)
        return self._end_val

    def _apply_value(self, value: Any, *, force: bool = False) -> None:
        if not isValid(self):
            return
        self._current_val = value
        if not force and self._last_emitted is not None:
            if isinstance(value, float) and isinstance(self._last_emitted, float):
                if abs(value - self._last_emitted) < 1e-5:
                    return
            elif value == self._last_emitted:
                return
        self._last_emitted = value
        if self._target is not None and self._prop is not None:
            if not isValid(self._target):
                self.stop()
                return
            if self._prop == "pos":
                self._target.move(value)
            elif self._prop == "windowOpacity":
                self._target.setWindowOpacity(float(value))
            elif self._prop == "opacity":
                self._target.setOpacity(float(value))
            else:
                self._target.setProperty(self._prop, value)
        if isValid(self) and not self.signalsBlocked():
            self.valueChanged.emit(value)

    def start(self) -> None:
        if not isValid(self):
            return
        self._generation += 1
        gen = self._generation
        self._last_emitted = None
        if self._duration_ms <= 0:
            self._running = False
            frame_clock().unregister(self)
            self._apply_value(self._end_val, force=True)
            if isValid(self) and self._generation == gen and not self.signalsBlocked():
                self.finished.emit()
            return
        self._running = True
        self._start_time = time.perf_counter() - self._elapsed_offset
        self._elapsed_offset = 0.0
        frame_clock().register(self)

    def stop(self) -> None:
        self._generation += 1
        was_running = self._running
        self._running = False
        self._elapsed_offset = 0.0
        if was_running and _CLOCK is not None and isValid(_CLOCK):
            _CLOCK.unregister(self)

    def _advance(self, now: float) -> None:
        if not isValid(self):
            return
        if self._target is not None and not isValid(self._target):
            self.stop()
            return
        gen = self._generation
        duration_s = max(1e-6, self._duration_ms / 1000.0)
        raw_t = min(1.0, max(0.0, (now - self._start_time) / duration_s))
        done = raw_t >= 1.0
        val = self._end_val if done else self._sample(raw_t)
        if done:
            self._running = False
            if _CLOCK is not None and isValid(_CLOCK):
                _CLOCK.unregister(self)
        self._apply_value(val, force=done)
        if done and isValid(self) and self._generation == gen and not self.signalsBlocked():
            self.finished.emit()
