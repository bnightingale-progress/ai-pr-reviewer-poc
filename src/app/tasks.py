"""Minimal in-memory task service for the AI PR Reviewer PoC."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Task:
    id: int
    title: str
    done: bool = False
    tags: list[str] = field(default_factory=list)


class TaskStore:
    def __init__(self) -> None:
        self._tasks: dict[int, Task] = {}
        self._next_id = 1

    def create(self, title: str, tags: list[str] | None = None) -> Task:
        cleaned = title.strip()
        if not cleaned:
            raise ValueError("Task title cannot be empty")
        normalized_tags = list(dict.fromkeys(tag.strip() for tag in (tags or []) if tag.strip()))
        task = Task(id=self._next_id, title=cleaned, tags=normalized_tags)
        self._tasks[task.id] = task
        self._next_id += 1
        return task

    def get(self, task_id: int) -> Task | None:
        return self._tasks.get(task_id)

    def complete(self, task_id: int) -> Task:
        task = self._tasks.get(task_id)
        if task is None:
            raise KeyError(f"Task {task_id} not found")
        task.done = True
        return task

    def list_open(self) -> list[Task]:
        return [task for task in self._tasks.values() if not task.done]

    def count_open(self) -> int:
        return sum(1 for task in self._tasks.values() if not task.done)
