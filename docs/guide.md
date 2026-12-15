# Task Service Guide

The task service stores in-memory tasks via `TaskStore` (`src/app/tasks.py`).

## Operations
- `create(title, tags=None)` - Creates a task, trimming and deduplicating tags.
- `get(task_id)` - Fetches a task by numeric ID.
- `complete(task_id)` - Marks an existing task as complete.
- `list_open()` - Returns all incomplete tasks.

## Tag Normalization
Tags passed to `create()` are trimmed of leading/trailing whitespace, blank strings are dropped, and duplicates are removed while preserving order.
