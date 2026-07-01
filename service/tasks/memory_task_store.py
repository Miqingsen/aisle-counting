from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from threading import Lock
from typing import Any


@dataclass
class TaskRecord:
    task_id: str
    task_type: str
    status: str = "pending"
    message: str = ""
    processed_frames: int = 0
    total_frames: int | None = None
    queue_position: int | None = None
    estimated_wait_time: int | None = None
    result: dict[str, Any] | None = None
    error: str = ""
    created_at: str = field(default_factory=lambda: datetime.now().isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now().isoformat())

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class TaskStore:
    def __init__(self) -> None:
        self._items: dict[str, TaskRecord] = {}
        self._lock = Lock()

    def create(self, task_id: str, task_type: str, message: str = "任务已提交") -> TaskRecord:
        with self._lock:
            item = TaskRecord(task_id=str(task_id), task_type=task_type, status="pending", message=message)
            self._items[item.task_id] = item
            return item

    def update(self, task_id: str, **values: Any) -> TaskRecord | None:
        with self._lock:
            item = self._items.get(str(task_id))
            if item is None:
                return None
            for key, value in values.items():
                if hasattr(item, key):
                    setattr(item, key, value)
            item.updated_at = datetime.now().isoformat()
            return item

    def get(self, task_id: str) -> TaskRecord | None:
        with self._lock:
            return self._items.get(str(task_id))

    def all(self) -> list[TaskRecord]:
        with self._lock:
            return list(self._items.values())


task_store = TaskStore()
