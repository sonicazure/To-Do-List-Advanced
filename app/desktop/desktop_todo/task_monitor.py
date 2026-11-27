"""Refresh the task history in-process as the worker writes to SQLite."""
import sqlite3
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QObject, QThreadPool, QTimer, Qt, Signal

from task_store import Tasks
from task_worker import ProcessLock


class TaskMonitor(QObject):
    changed = Signal(dict)
    _finished = Signal(dict)

    def __init__(self, directory, parent=None):
        super().__init__(parent)
        self.directory = Path(directory)
        self.database = self.directory / 'tasks.sqlite3'
        self._store = None
        self._watching = self._stopped = self._reading = self._pending = False
        self._watcher = QFileSystemWatcher(self)
        self._watcher.fileChanged.connect(self._filesystem_changed)
        self._watcher.directoryChanged.connect(self._filesystem_changed)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.refresh)
        self._finished.connect(self._accept, Qt.ConnectionType.QueuedConnection)

    def start(self):
        self._watching = True
        self._watch_paths()
        self.refresh()

    def _watch_paths(self):
        directory = next(path for path in (self.directory, *self.directory.parents) if path.is_dir())
        wanted = {str(directory)}
        for path in (self.database, self.database.with_suffix('.sqlite3-wal')):
            if path.is_file():
                wanted.add(str(path))
        current = set(self._watcher.files() + self._watcher.directories())
        if current - wanted:
            self._watcher.removePaths(sorted(current - wanted))
        if wanted - current:
            self._watcher.addPaths(sorted(wanted - current))

    def _filesystem_changed(self, _path):
        if self._watching and (not self._timer.isActive() or self._timer.remainingTime() > 100):
            self._timer.start(100)

    def refresh(self):
        if self._stopped:
            return
        if self._reading:
            self._pending = True
            return
        self._timer.stop()
        if self._watching:
            self._watch_paths()
        self._reading = True
        QThreadPool.globalInstance().start(self._read)

    def _read(self):
        try:
            result = {'tasks': self._list()}
        except (OSError, sqlite3.Error, ValueError) as error:
            result = {'error': f'无法读取翻译任务：{error}'}
        try:
            self._finished.emit(result)
        except RuntimeError:
            pass  # The frontend may have closed while SQLite was being read.

    def _list(self):
        if not self.database.is_file():
            self._store = None
            return []
        if self._store is None:
            self._store = Tasks(self.directory)
        rows = self._store.list()
        if any(row['status'] == 'running' for row in rows):
            # Guard recovery against a worker claiming a task concurrently.
            dispatch = ProcessLock(self.directory / 'dispatch.lock')
            if dispatch.acquire():
                try:
                    worker = ProcessLock(self.directory / 'worker.lock')
                    if worker.acquire():
                        try:
                            self._store.recover()
                        finally:
                            worker.release()
                        rows = self._store.list()
                finally:
                    dispatch.release()
        return rows

    def _accept(self, result):
        self._reading = False
        if self._stopped:
            return
        self.changed.emit(result)
        if self._pending:
            self._pending = False
            self._timer.start(0)
        elif self._watching and not self._timer.isActive():
            if 'error' in result or any(row['status'] in ('queued', 'running') for row in result['tasks']):
                # A worker can exit without touching the database again.
                self._timer.start(1500)

    def stop(self):
        self._stopped = True
        self._watching = False
        self._timer.stop()
        paths = self._watcher.files() + self._watcher.directories()
        if paths:
            self._watcher.removePaths(paths)
