"""The original flat todo list, with atomic writes and reversible deletion."""
from copy import deepcopy
from datetime import date
from pathlib import Path
from uuid import uuid4
from .model import atomic_json, read_json, DataError


def local_day():
    return date.today().isoformat()


class ClassicStore:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / 'todos.json'
        has_todos = self.path.exists() or self.path.with_name(self.path.name + '.bak').exists()
        self.tasks = read_json(self.path) if has_todos else []
        if not isinstance(self.tasks, list):
            raise DataError('待办文件格式无效，原文件未修改。')
        ids = set();activity_ids=set()
        for index, task in enumerate(self.tasks):
            if (not isinstance(task, dict) or not isinstance(task.get('id'), int)
                    or task['id'] in ids or not isinstance(task.get('text'), str)):
                raise DataError('待办数据不完整，原文件未修改。')
            ids.add(task['id'])
            task.setdefault('done', False)
            task.setdefault('seq', index)
            # Legacy IDs are deterministic even if a later write fails. New
            # tasks get independent identities because integer IDs can be reused.
            key=task.setdefault('activity_id',f'legacy-{task["id"]}')
            if not isinstance(key,str) or not key or key in activity_ids:
                raise DataError('待办统计标识无效，原文件未修改。')
            activity_ids.add(key)
        self.daily_path=self.directory/'daily-progress.json'
        self.deleted_day='';self.deleted_keys=set()
        if self.daily_path.exists() or self.daily_path.with_name(self.daily_path.name + '.bak').exists():
            daily=read_json(self.daily_path)
            if (not isinstance(daily,dict) or not isinstance(daily.get('date'),str)
                    or not isinstance(daily.get('deleted'),list)
                    or any(not isinstance(key,str) or not key for key in daily['deleted'])):
                raise DataError('当日统计文件格式无效，原文件未修改。')
            try:date.fromisoformat(daily['date'])
            except ValueError:raise DataError('当日统计日期无效，原文件未修改。')
            self.deleted_day=daily['date'];self.deleted_keys=set(daily['deleted'])
        self.history = []

    def daily_summary(self):
        today=local_day()
        live={task['activity_id'] for task in self.tasks}
        completed={task['activity_id'] for task in self.tasks if task.get('completed_on')==today}
        deleted=self.deleted_keys if self.deleted_day==today else set()
        return len(completed | (deleted-live)),sum(not task['done'] for task in self.tasks)

    def record_deletions(self,tasks):
        if not tasks:return
        today=local_day()
        keys=set(self.deleted_keys) if self.deleted_day==today else set()
        keys.update(task['activity_id'] for task in tasks)
        if self.deleted_day==today and keys==self.deleted_keys:return
        # Write ahead of removing rows. A failed todo write or an undo leaves
        # the row live, so daily_summary excludes that pending deletion.
        atomic_json(self.daily_path,{'date':today,'deleted':sorted(keys)})
        self.deleted_day=today;self.deleted_keys=keys

    def ordered(self):
        return sorted(self.tasks, key=lambda t: (bool(t['done']), t['seq']))

    def task(self, tid):
        return next(t for t in self.tasks if t['id'] == tid)

    def change(self, callback, undo=False):
        previous = deepcopy(self.tasks)
        try:
            result = callback()
            atomic_json(self.path, self.tasks)
        except Exception:
            self.tasks = previous
            raise
        if undo:
            live={task['activity_id'] for task in self.tasks}
            removed=[task for task in previous if task['activity_id'] not in live]
            if removed:
                self.history.append(removed)
                self.history = self.history[-30:]
        return result

    def save(self, text, tid=None):
        text = text.rstrip()
        if not text.strip():
            raise ValueError('请填写待办内容。')
        if len(text) > 10000:
            raise ValueError('待办内容请控制在 10000 字以内。')
        def edit():
            if tid is None:
                task = dict(id=max((t['id'] for t in self.tasks), default=0) + 1,
                            seq=max((t['seq'] for t in self.tasks), default=0) + 1,
                            text=text, done=False,activity_id=uuid4().hex)
                self.tasks.append(task)
            else:
                task = self.task(tid)
                task['text'] = text
            return task['id']
        return self.change(edit)

    def toggle(self, tid):
        def edit():
            task = self.task(tid)
            task['done'] = not task['done']
            if task['done']:task['completed_on']=local_day()
        self.change(edit)

    def delete(self, tid):
        def delete():
            task=self.task(tid)
            self.record_deletions([task])
            self.tasks.remove(task)
        self.change(delete, undo=True)

    def clear_done(self):
        def clear():
            self.record_deletions([task for task in self.tasks if task['done']])
            self.tasks = [t for t in self.tasks if not t['done']]
        self.change(clear, undo=True)

    def move(self, tid, before=None):
        if tid == before:
            return
        def edit():
            task = self.task(tid)
            rows = [t for t in self.ordered() if t['id'] != tid]
            index = next((i for i, t in enumerate(rows) if t['id'] == before), len(rows))
            rows.insert(index, task)
            for index, row in enumerate(rows):
                row['seq'] = index
        self.change(edit)

    def undo(self):
        if not self.history:
            return
        current=deepcopy(self.tasks)
        live={task['activity_id'] for task in current}
        ids={task['id'] for task in current}
        restored=[]
        for task in deepcopy(self.history[-1]):
            if task['activity_id'] in live:continue
            if task['id'] in ids:task['id']=max(ids,default=0)+1
            ids.add(task['id']);live.add(task['activity_id']);restored.append(task)
        # Restore only the deleted rows; keep later additions, edits and checks.
        rows=sorted(restored+current,key=lambda task:task['seq'])
        for index,task in enumerate(rows):task['seq']=index
        atomic_json(self.path, rows)
        self.tasks = rows
        self.history.pop()
