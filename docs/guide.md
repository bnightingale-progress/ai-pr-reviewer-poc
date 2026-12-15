# Task Service Guide

The task service stores in-memory tasks via `TaskStore` (`src/app/tasks.py`).

## Operations
- `create(title, tags=None)` - Creates a task, trimming and deduplicating tags.
- `get(task_id)` - Fetches a task by numeric ID.
- `complete(task_id)` - Marks an existing task as complete.
- `list_open()` - Returns all incomplete tasks.
