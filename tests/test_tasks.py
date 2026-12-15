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


def test_tags_are_trimmed_deduplicated_and_blank_entries_dropped():
    store = TaskStore()
    task = store.create("Ship release", tags=[" semantics ", "", "   ", "semantics", "backend"])
    assert task.tags == ["semantics", "backend"]


def test_count_open_tracks_incomplete_tasks():
    store = TaskStore()
    assert store.count_open() == 0
    first = store.create("First")
    store.create("Second")
    assert store.count_open() == 2
    store.complete(first.id)
    assert store.count_open() == 1
