"""Move the actual card; preview order without writing until release, with continuous edge autoscroll."""
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtWidgets import QWidget
from .classic_metrics import CARD_GAP


class CardDrag:
    def __init__(self, host):
        self.host = host
        self.card = None
        self._last_global = None
        self._scroll_speed = 0
        self._scroll_timer = QTimer(host)
        self._scroll_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._scroll_timer.setInterval(14)
        self._scroll_timer.timeout.connect(self._auto_scroll_step)

    def begin(self, card):
        if self.card is not None or card.editor is not None:
            return
        self.card = card
        self.original = [c.task['id'] for c in self.host.cards]
        self.offset = card.press_point.y()
        self._last_global = None
        self._scroll_speed = 0
        self.host.dragging_task = True
        self.host.content.update()
        for row in self.host.cards:
            row.motion.stop()
            row.click_timer.stop()
            row.hold_timer.stop()
        card.setFocus()
        card.setCursor(Qt.CursorShape.ClosedHandCursor)
        card.raise_()
        card.grabMouse()
        card.update()

    def _auto_scroll_step(self):
        if self.card is None or self._last_global is None or not self._scroll_speed:
            self._scroll_timer.stop()
            return
        scrollbar = self.host.todo_scroll.verticalScrollBar()
        before = scrollbar.value()
        scrollbar.setValue(before + self._scroll_speed)
        if scrollbar.value() != before:
            self._reposition(self._last_global)

    def update(self, global_point):
        if self.card is None:
            return
        self._last_global = QPoint(global_point)
        viewport = self.host.todo_scroll.viewport()
        local = viewport.mapFromGlobal(global_point)
        edge = 24
        if local.y() < edge:
            depth = max(1, edge - local.y())
            self._scroll_speed = -max(3, min(11, round(depth * 0.45)))
            if not self._scroll_timer.isActive():
                self._scroll_timer.start()
        elif local.y() > viewport.height() - edge:
            depth = max(1, local.y() - (viewport.height() - edge))
            self._scroll_speed = max(3, min(11, round(depth * 0.45)))
            if not self._scroll_timer.isActive():
                self._scroll_timer.start()
        else:
            self._scroll_speed = 0
            self._scroll_timer.stop()
        self._reposition(global_point)

    def _reposition(self, global_point):
        card = self.card
        if card is None:
            return
        point = self.host.content.mapFromGlobal(global_point)
        new_y = max(0, min(point.y() - self.offset, self.host.content.height() - card.height()))
        if new_y != card.y():
            card.move(0, new_y)
        rows = self.host.cards
        index = rows.index(card)
        positions = {}
        y = 0
        for row in rows:
            positions[row] = y
            y += row.height() + CARD_GAP
        target = index
        while target + 1 < len(rows) and rows[target + 1].task['done'] == card.task['done']:
            other = rows[target + 1]
            if point.y() <= positions[other] + other.height() / 2:
                break
            target += 1
        while target > 0 and rows[target - 1].task['done'] == card.task['done']:
            other = rows[target - 1]
            if point.y() >= positions[other] + other.height() / 2:
                break
            target -= 1
        if target == index:
            return
        rows.remove(card)
        rows.insert(target, card)
        y = 0
        for row in rows:
            if row is not card:
                destination = QPoint(0, y)
                if row.pos() != destination and (row.motion.endValue() != destination or row.motion.state() != row.motion.State.Running):
                    row.motion.stop()
                    row.motion.setStartValue(row.pos())
                    row.motion.setEndValue(destination)
                    row.motion.start()
            y += row.height() + CARD_GAP
        card.raise_()

    def finish(self, cancel=False):
        self._scroll_timer.stop()
        self._scroll_speed = 0
        self._last_global = None
        card = self.card
        if card is None:
            return
        self.card = None
        self.host.dragging_task = False
        card.pressed = False
        card.setCursor(Qt.CursorShape.PointingHandCursor)
        if QWidget.mouseGrabber() is card:
            card.releaseMouse()
        order = [row.task['id'] for row in self.host.cards]
        if not cancel and order != self.original:
            index = order.index(card.task['id'])
            before = order[index + 1] if index + 1 < len(order) else None
            self.host.change(lambda: self.host.store.move(card.task['id'], before), reflow=False)
        self.host.rebuild(animate=True)
