"""One-time, backed-up transfer of upgraded tasks to the original flat list."""
from pathlib import Path
from .model import read_json, atomic_json, normalize


def prepare_classic_data(directory):
    directory = Path(directory)
    source = directory / "workspace.json"
    marker = directory / "classic-migration.json"
    if not source.exists() or marker.exists():
        return False
    # Validation errors stop startup rather than replacing tasks with an empty list.
    data = normalize(read_json(source))
    groups = {group["id"]: index for index, group in enumerate(data["groups"])}
    tasks = sorted(data["tasks"], key=lambda task: (groups[task["group_id"]], task["seq"]))
    for index, task in enumerate(tasks):
        task["seq"] = index
    atomic_json(directory / "todos.json", tasks)
    atomic_json(marker, {"source": "workspace.json", "version": 1})
    return True
