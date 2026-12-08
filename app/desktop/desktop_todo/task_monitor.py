"""Refresh the task history in-process as the worker writes to SQLite.

性能优化：
- 通过 (sqlite3, 非空 wal) 文件指纹过滤 SQLite WAL 只读连接创建/删除 -shm/-wal 引起的自激目录振荡，
  彻底根除原先每 100ms 一次、每次阻塞主线程 35-45ms 的死循环；
- 后台线程内比对数据内容去重，无实际变动零打扰主线程；
- 动画运行期间自动退让延后交付 UI 更新，保证切换工作区与展开动画全程零主线程抢占。
"""
import os
import sqlite3
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QObject, QThreadPool, QTimer, Qt, Signal

from task_store import Tasks
from task_worker import ProcessLock
from .motion_engine import is_any_animation_running


class TaskMonitor(QObject):
    changed = Signal(dict)
    _finished = Signal(dict)

    def __init__(self, directory, parent=None):
        super().__init__(parent)
        self.directory = Path(directory)
        self.database = self.directory / 'tasks.sqlite3'
        self._store = None
        self._watching = self._stopped = self._reading = self._pending = False
        self._last_fingerprint = None
        self._last_rows = None
        self._deferred_result = None
        self._watcher = QFileSystemWatcher(self)
        self._watcher.fileChanged.connect(self._filesystem_changed)
        self._watcher.directoryChanged.connect(self._filesystem_changed)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.refresh)
        self._defer_timer = QTimer(self)
        self._defer_timer.setSingleShot(True)
        self._defer_timer.timeout.connect(self._flush_deferred)
        self._finished.connect(self._accept, Qt.ConnectionType.QueuedConnection)

    def _db_fingerprint(self):
        """仅检查主库与非空 WAL 的 (mtime_ns, size)，免疫 -shm 与空 -wal 的假警报。"""
        db_stat = None
        wal_stat = None
        try:
            st = os.stat(self.database)
            db_stat = (st.st_mtime_ns, st.st_size)
        except OSError:
            pass
        try:
            st = os.stat(self.database.with_suffix('.sqlite3-wal'))
            if st.st_size > 0:
                wal_stat = (st.st_mtime_ns, st.st_size)
        except OSError:
            pass
        return (db_stat, wal_stat)

    def start(self):
        self._watching = True
        self._watch_paths()
        self.refresh(force=True)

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
        if not self._watching or self._stopped:
            return
        # 过滤掉自身只读连接建立/关闭 WAL 导致的 -shm / 0 字节 -wal 目录事件（防止 100ms 自激死循环）
        fp = self._db_fingerprint()
        if self._last_fingerprint is not None and fp == self._last_fingerprint:
            return
        if not self._timer.isActive() or self._timer.remainingTime() > 120:
            self._timer.start(120)

    def refresh(self, force=False):
        if self._stopped:
            return
        if self._reading:
            self._pending = True
            return
        self._timer.stop()
        if self._watching:
            self._watch_paths()
        fp = self._db_fingerprint()
        if not force and self._last_fingerprint is not None and fp == self._last_fingerprint:
            return
        self._reading = True
        QThreadPool.globalInstance().start(lambda _force=force: self._read(_force))

    def _read(self, force=False):
        try:
            rows = self._list()
            fp = self._db_fingerprint()
            self._last_fingerprint = fp
            if not force and self._last_rows is not None and rows == self._last_rows:
                result = {'unchanged': True, 'tasks': rows}
            else:
                self._last_rows = rows
                result = {'tasks': rows}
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

    def _flush_deferred(self):
        if self._stopped or self._deferred_result is None:
            return
        if is_any_animation_running():
            self._defer_timer.start(50)
            return
        result = self._deferred_result
        self._deferred_result = None
        self.changed.emit(result)

    def _accept(self, result):
        self._reading = False
        if self._stopped:
            return
        if not result.get('unchanged'):
            if is_any_animation_running():
                # 动画活跃期暂缓交付后台表格刷新，绝不抢占动画帧
                self._deferred_result = result
                self._defer_timer.start(60)
            else:
                self._deferred_result = None
                self.changed.emit(result)
        if self._pending:
            self._pending = False
            self._timer.start(60)
        elif self._watching and not self._timer.isActive():
            tasks = result.get('tasks', ())
            if 'error' in result or any(row['status'] in ('queued', 'running') for row in tasks):
                # A worker can exit without touching the database again.
                self._timer.start(1500)

    def stop(self):
        self._stopped = True
        self._watching = False
        self._deferred_result = None
        self._timer.stop()
        self._defer_timer.stop()
        paths = self._watcher.files() + self._watcher.directories()
        if paths:
            self._watcher.removePaths(paths)
