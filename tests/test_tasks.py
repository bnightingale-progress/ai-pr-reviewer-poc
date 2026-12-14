import pytest

from app.tasks import TaskStore


def test_create_and_complete_task():
    store = TaskStore()
    task = store.create("Review PR", tags=["semantics"])
    assert task.id == 1
    assert task.done is False
    assert store.list_open() == [task]

    completed = store.complete(task.id)
    assert completed.done is True
    assert store.list_open() == []


def test_empty_title_rejected():
    store = TaskStore()
    with pytest.raises(ValueError, match="empty"):
        store.create("   ")
