"""Atomic image layout and durable, short-lived deletion tombstones."""
from copy import deepcopy
import hashlib
import json
import math
import os
from pathlib import Path
import re
import time
from uuid import uuid4
from .model import atomic_json, read_json, DataError
from atomic_io import replace_with_retry, sha256_file

EXTENSIONS = {'.png', '.jpg', '.jpeg', '.webp', '.bmp', '.gif', '.tif', '.tiff'}
MAX_FILE_BYTES = 128 * 1024 * 1024
DELETE_GRACE_SECONDS = 2.5


class PictureStore:
    def __init__(self, directory):
        self.root = Path(directory) / 'pictures'
        self.assets = self.root / 'assets'
        self.path = self.root / 'board.json'
        has_state = self.path.exists() or self.path.with_name(self.path.name + '.bak').exists()
        data = read_json(self.path) if has_state else dict(version=2, entries=[])
        self.entries = self._validate(data)
        self.removed = []
        if not isinstance(data.get('removed',[]),list):raise DataError('贴图移除记录无效，原文件已保留。')
        for record in data.get('removed', []):
            if not isinstance(record, dict) or not isinstance(record.get('expires'), (int,float)) or not math.isfinite(record['expires']):
                raise DataError('贴图移除记录无效，原文件已保留。')
            entry = self._validate(dict(version=2, entries=[record.get('entry')]))[0]
            if not any(item['id'] == entry['id'] for item in self.entries):
                self.removed.append(dict(entry=entry, expires=float(record['expires'])))
        self.history = []
        self.cleanup_errors = []
        self.purge()

    @staticmethod
    def _validate(data):
        if not isinstance(data,dict) or data.get('version') not in (1,2) or not isinstance(data.get('entries'),list):
            raise DataError('贴图记录格式无效，原文件已保留。')
        entries, seen = [], set()
        for item in data['entries']:
            if (not isinstance(item,dict) or not re.fullmatch(r'[a-f0-9]{64}',str(item.get('id','')))
                    or item.get('extension') not in EXTENSIONS or not isinstance(item.get('name'),str) or item['id'] in seen):
                raise DataError('贴图记录不完整，原文件已保留。')
            entry=dict(id=item['id'],extension=item['extension'],name=item['name'][:240],locked=bool(item.get('locked',False)))
            for key in ('x','y','w','h','z'):
                if key in item:
                    value=item[key]
                    if not isinstance(value,(int,float)) or not math.isfinite(value) or abs(value)>1_000_000:
                        raise DataError('贴图位置或大小无效，原文件已保留。')
                    entry[key]=float(value)
            entries.append(entry);seen.add(entry['id'])
        return entries

    def asset(self,entry):
        target=self.assets/(entry['id']+entry['extension'])
        if self.assets.resolve().parent != self.root.resolve() or target.is_symlink() or target.resolve().parent != self.assets.resolve():
            raise DataError('贴图副本路径无效，原文件已保留。')
        return target

    def _save(self,entries,removed):
        atomic_json(self.path,dict(version=2,entries=entries,removed=removed))

    def commit(self,entries):
        candidate=self._validate(dict(version=2,entries=entries))
        if candidate==self.entries:return False
        self._save(candidate,self.removed)
        self.history.append(deepcopy(self.entries));self.history=self.history[-10:]
        self.entries=candidate
        return True

    def add(self,data,extension,name):
        if not data or len(data)>MAX_FILE_BYTES or extension not in EXTENSIONS:
            raise ValueError('图片格式不支持或文件超过 128 MB。')
        identifier=hashlib.sha256(data).hexdigest()
        existing=next((item for item in self.entries if item['id']==identifier),None)
        entry=existing or dict(id=identifier,extension=extension,name=str(name)[:240],locked=False)
        self.assets.mkdir(parents=True,exist_ok=True)
        target=self.asset(entry);temporary=self.assets/(uuid4().hex+'.tmp')
        try:
            if not target.is_file() or sha256_file(target)!=identifier:
                with temporary.open('xb') as stream:
                    stream.write(data);stream.flush();os.fsync(stream.fileno())
                replace_with_retry(temporary,target)
            if not existing:
                pending=[record for record in self.removed if record['entry']['id']!=identifier]
                candidate=self._validate(dict(version=2,entries=self.entries+[entry]))
                self._save(candidate,pending)
                self.history.append(deepcopy(self.entries));self.history=self.history[-10:]
                self.entries,self.removed=candidate,pending
        finally:temporary.unlink(missing_ok=True)
        return next(item for item in self.entries if item['id']==identifier),existing is None

    def remove_many(self,identifiers):
        identifiers=set(identifiers)
        deleted=[item for item in self.entries if item['id'] in identifiers and not item['locked']]
        if not deleted:return []
        ids={item['id'] for item in deleted}
        candidate=[item for item in self.entries if item['id'] not in ids]
        expiry=time.time()+DELETE_GRACE_SECONDS
        pending=self.removed+[dict(entry=deepcopy(item),expires=expiry) for item in deleted]
        self._save(candidate,pending)
        self.entries,self.removed=candidate,pending
        return deleted

    def remove(self,identifier):
        return bool(self.remove_many([identifier]))

    def undo(self):
        self.purge()
        if self.removed:
            expiry=max(record['expires'] for record in self.removed)
            restored=[record['entry'] for record in self.removed if record['expires']==expiry]
            pending=[record for record in self.removed if record['expires']!=expiry]
            candidate=self.entries+restored
            self._save(candidate,pending);self.entries,self.removed=candidate,pending
            return True
        if self.history:
            active={item['id'] for item in self.entries}
            previous=[item for item in self.history[-1] if item['id'] in active]
            # Undo layout/locking; imports are not silently deleted by layout undo.
            previous += [item for item in self.entries if not any(old['id']==item['id'] for old in previous)]
            self._save(previous,self.removed);self.entries=previous;self.history.pop()
            return True
        return False

    def purge(self,force=False):
        alive=[] if force else [record for record in self.removed if record['expires']>time.time()]
        if alive!=self.removed:
            self._save(self.entries,alive);self.removed=alive
        keep={entry['id']+entry['extension'] for entry in self.entries}
        keep.update(record['entry']['id']+record['entry']['extension'] for record in self.removed)
        self.cleanup_errors=[]
        if not self.assets.exists() or self.assets.resolve().parent!=self.root.resolve():return
        # Backups may not resurrect metadata whose image copy is being retired.
        backup=Path(str(self.path)+'.bak')
        if backup.exists():
            temporary=self.root/(uuid4().hex+'.tmp')
            try:
                data=read_json(backup)
                old=self._validate(data)
                safe=[entry for entry in old if entry['id']+entry['extension'] in keep]
                if len(safe)!=len(old) or any(record['entry']['id']+record['entry']['extension'] not in keep for record in data.get('removed',[])):
                    temporary.write_text(json.dumps(dict(version=2,entries=safe,removed=[]),ensure_ascii=False,indent=2),encoding='utf-8')
                    replace_with_retry(temporary,backup)
            except (OSError,ValueError,DataError,KeyError,TypeError):
                self.cleanup_errors.append('backup');return
            finally:temporary.unlink(missing_ok=True)
        valid={entry['id'] for entry in self.entries}|{record['entry']['id'] for record in self.removed}
        self.history=[[entry for entry in entries if entry['id'] in valid] for entries in self.history]
        for target in self.assets.iterdir():
            if target.name in keep or target.suffix not in EXTENSIONS or not re.fullmatch(r'[a-f0-9]{64}',target.stem):continue
            if target.is_symlink() or not target.is_file() or target.resolve().parent!=self.assets.resolve():continue
            try:target.unlink()
            except OSError:self.cleanup_errors.append(target.name)

    def close(self):
        self.purge(force=True)
