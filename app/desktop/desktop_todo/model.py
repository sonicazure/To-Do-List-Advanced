"""Atomic JSON persistence and validation for legacy data migration."""
from copy import deepcopy
from datetime import datetime
import json
import os
from pathlib import Path
import shutil

DEFAULT_GROUP = "inbox"


def parse_due(value):
    if not value:
        return None
    result = datetime.fromisoformat(value)
    if result.tzinfo is not None:
        result = result.astimezone().replace(tzinfo=None)
    return result.replace(second=0, microsecond=0)


class DataError(Exception):
    pass


def read_json(path):
    with Path(path).open(encoding="utf-8") as source:
        return json.load(source)


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    try:
        with temp.open("w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        if path.exists():
            shutil.copy2(path, str(path) + ".bak")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def normalize(data):
    if not isinstance(data, dict) or data.get("version") != 2:
        raise DataError("数据格式不受支持，未修改原文件。")
    result = deepcopy(data)
    groups = result.get("groups")
    tasks = result.get("tasks")
    if not isinstance(groups, list) or not isinstance(tasks, list):
        raise DataError("任务或分组数据不完整。")
    group_ids = set()
    for group in groups:
        if (not isinstance(group, dict) or not isinstance(group.get("id"), str)
                or not isinstance(group.get("name"), str) or not group["name"].strip()
                or group["id"] in group_ids):
            raise DataError("分组数据无效。")
        group_ids.add(group["id"])
        group.setdefault("collapsed", False)
    if DEFAULT_GROUP not in group_ids:
        groups.insert(0, dict(id=DEFAULT_GROUP, name="待办", collapsed=False))
        group_ids.add(DEFAULT_GROUP)
    ids = set()
    for index, task in enumerate(tasks):
        if (not isinstance(task, dict) or not isinstance(task.get("id"), int)
                or task["id"] in ids or not isinstance(task.get("text"), str)):
            raise DataError("任务数据无效，未忽略或删除任何任务。")
        ids.add(task["id"])
        task["done"] = bool(task.get("done", False))
        if not isinstance(task.get("seq"), (int, float)):
            task["seq"] = index
        if task.get("group_id") not in group_ids:
            task["group_id"] = DEFAULT_GROUP
        try:
            due = parse_due(task.get("due"))
            task["due"] = due.isoformat(timespec="minutes") if due else None
        except (ValueError, TypeError):
            raise DataError("存在无法识别的任务日期，请检查数据文件。") from None
    return result
