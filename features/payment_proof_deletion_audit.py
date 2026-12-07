"""Append-only record of every payment-proof deletion, refused ones included.

Deleting a proof removes its record from the candidate. The record itself is
kept here, whole, with who asked, when, which rows held it, whether its
screenshot was still stored and what the verified figures were before and
after, so a deletion can always be explained and, if need be, undone by hand.
Entries are only ever appended; nothing here edits or removes one.
"""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from threading import RLock
from typing import Any

_lock = RLock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load(path: str, *, keep_unreadable: bool = False) -> dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        if not isinstance(data, dict):
            raise ValueError("not a log")
    except FileNotFoundError:
        data = {}
    except (OSError, ValueError):
        # A log that cannot be read is never written over: before the next
        # entry starts a fresh one, the old file is moved aside, whole.
        if keep_unreadable and os.path.exists(path):
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
            os.replace(path, f"{path}.unreadable-{stamp}")
        data = {}
    data.setdefault("schema_version", 1)
    data.setdefault("entries", [])
    return data


def record(path: str, entry: dict[str, Any]) -> dict[str, Any]:
    """Append one entry to the log at `path` and return it as stored."""
    stored = {
        "entry_id": f"ppd_{uuid.uuid4().hex[:16]}",
        "recorded_at": _now(),
        **entry,
    }
    parent = os.path.dirname(path)
    with _lock:
        if parent:
            os.makedirs(parent, exist_ok=True)
        data = _load(path, keep_unreadable=True)
        data["entries"].append(stored)
        data["updated_at"] = stored["recorded_at"]
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    return stored


def entries(path: str, *, proof_id: str = "") -> list[dict[str, Any]]:
    rows = list(_load(path).get("entries") or [])
    if proof_id:
        rows = [row for row in rows if row.get("proof_id") == str(proof_id)]
    return rows
