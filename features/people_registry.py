"""Who the business rules name, kept out of the code.

Some Operations rules are about particular people: which referrer receives the
profile-closure bonus, who books a slot when the form names no referrer, which
staff attend interviews, which name variants are one candidate, which
candidates are complimentary or book last, which names a payment receipt may
print for the company account. Those names are personal data, and the
repository is public, so they live in a private JSON file on the Operations
data volume instead:

    PEOPLE_REGISTRY_FILE, else <OPERATIONS_DATA_DIR>/people_registry.json

The volume is in the host's nightly backup and its restore test, so the file
travels with the data the rules apply to.

Phase 1 (this module, while `features.people_registry_defaults` exists): the
values the code carried until now are the fallback. At start-up the app writes
them to the file when it is missing, then reads the file. `status()` says which
source answered and `self_check()` proves, over the stored names, that the
registry-driven rules give exactly the answers the old inline rules gave.

Phase 2 removes the embedded values: a missing or malformed file then stops
the service at start-up instead of quietly changing who a candidate is.

The file is read once per process (the service restarts on every release);
`reload()` re-reads it.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Iterable, Mapping

_log = logging.getLogger(__name__)

REGISTRY_FILE_ENV = "PEOPLE_REGISTRY_FILE"
REGISTRY_FILENAME = "people_registry.json"
SCHEMA_VERSION = 1

# Field -> kind. "str": one name; "list": names in order; "map": name -> name;
# "hints": word -> name fragments; "patterns": [{pattern, name}].
FIELDS: dict[str, str] = {
    # Referrers
    "profile_closure_admin_reference": "str",
    "default_slot_booker_reference": "str",
    "handler_payout_excluded_reference_keys": "list",
    "handler_reference_presets": "list",
    "merge_preferred_reference": "str",
    "merge_preferred_reference_name_keys": "list",
    # Public slot booking
    "public_slot_booker_names": "list",
    "public_slot_booking_excluded": "list",
    # Interview attendees (staff; "Tool" is not a person and stays in code)
    "interview_attendee_staff": "list",
    "default_interview_attendee": "str",
    # Candidates
    "candidate_name_aliases": "map",
    "candidate_name_patterns": "patterns",
    "candidate_search_hints": "hints",
    "free_service_name_fragments": "list",
    "low_priority_slot_booker_fragments": "list",
    # Payments
    "company_payment_receiver_names": "list",
    "payment_prompt_payee_example": "str",
}


class RegistryUnavailable(RuntimeError):
    """The people registry file is missing or unreadable."""


@dataclass(frozen=True)
class Registry:
    values: Mapping[str, Any]
    source: str  # "file" | "embedded"
    path: str
    error: str = ""
    patterns: tuple = ()  # candidate_name_patterns, compiled


_lock = threading.RLock()
_current: Registry | None = None


def registry_path() -> Path:
    explicit = (os.getenv(REGISTRY_FILE_ENV) or "").strip()
    if explicit:
        return Path(explicit)
    from core.config import DATA_DIR

    return Path(DATA_DIR) / REGISTRY_FILENAME


def _embedded() -> dict[str, Any] | None:
    """Phase 1 fallback: the values the code carried. None once removed."""
    try:
        from features import people_registry_defaults
    except ImportError:
        return None
    return json.loads(json.dumps(people_registry_defaults.EMBEDDED))


def _validate(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("the registry must be a JSON object")
    version = raw.get("schema_version")
    if version != SCHEMA_VERSION:
        raise ValueError(f"schema_version must be {SCHEMA_VERSION}")
    out: dict[str, Any] = {}
    for field, kind in FIELDS.items():
        if field not in raw:
            raise ValueError(f"missing field: {field}")
        value = raw[field]
        if kind == "str":
            if not isinstance(value, str):
                raise ValueError(f"{field} must be a string")
            out[field] = value
        elif kind == "list":
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                raise ValueError(f"{field} must be a list of strings")
            out[field] = tuple(value)
        elif kind == "map":
            if not isinstance(value, dict) or not all(
                isinstance(k, str) and isinstance(v, str) for k, v in value.items()
            ):
                raise ValueError(f"{field} must map strings to strings")
            out[field] = MappingProxyType(dict(value))
        elif kind == "hints":
            if not isinstance(value, dict) or not all(
                isinstance(k, str) and isinstance(v, list) and all(isinstance(p, str) for p in v)
                for k, v in value.items()
            ):
                raise ValueError(f"{field} must map words to lists of strings")
            out[field] = MappingProxyType({k: tuple(v) for k, v in value.items()})
        elif kind == "patterns":
            if not isinstance(value, list):
                raise ValueError(f"{field} must be a list")
            rules = []
            for item in value:
                if not (
                    isinstance(item, dict)
                    and isinstance(item.get("pattern"), str)
                    and isinstance(item.get("name"), str)
                ):
                    raise ValueError(f"{field} entries need a pattern and a name")
                re.compile(item["pattern"])
                rules.append(MappingProxyType({"pattern": item["pattern"], "name": item["name"]}))
            out[field] = tuple(rules)
    if out["default_interview_attendee"] and out["default_interview_attendee"] not in out["interview_attendee_staff"]:
        raise ValueError("default_interview_attendee must be one of interview_attendee_staff")
    return out


def _install(values: dict[str, Any], *, source: str, path: Path, error: str = "") -> Registry:
    global _current
    patterns = tuple(
        (re.compile(rule["pattern"]), rule["name"]) for rule in values["candidate_name_patterns"]
    )
    reg = Registry(values=MappingProxyType(values), source=source, path=str(path), error=error,
                   patterns=patterns)
    _current = reg
    return reg


def _load() -> Registry:
    path = registry_path()
    error = ""
    if path.is_file():
        try:
            return _install(_validate(json.loads(path.read_text(encoding="utf-8"))), source="file", path=path)
        except (OSError, ValueError) as exc:
            error = f"{type(exc).__name__}: {exc}"
            _log.error("People registry %s is unreadable (%s)", path, error)
    embedded = _embedded()
    if embedded is None:
        raise RegistryUnavailable(error or f"people registry file not found at {path}")
    return _install(_validate(embedded), source="embedded", path=path, error=error)


def get() -> Registry:
    current = _current
    if current is not None:
        return current
    with _lock:
        return _current if _current is not None else _load()


def reload() -> Registry:
    global _current
    with _lock:
        _current = None
        return _load()


def _write_private(path: Path, payload: dict[str, Any]) -> None:
    """Atomic write, readable by the service user only."""
    fd, tmp = tempfile.mkstemp(prefix=".people_registry.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2, sort_keys=True)
            fh.write("\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def ensure_seeded() -> dict[str, Any]:
    """At start-up: write the embedded values to the file when it is missing.

    Never overwrites an existing file, and never creates the data directory
    itself. Returns `status()`.
    """
    with _lock:
        path = registry_path()
        embedded = _embedded()
        if not path.exists() and embedded is not None and path.parent.is_dir():
            _validate(embedded)
            _write_private(path, embedded)
            _log.info("People registry written to %s from the embedded values", path)
        reload()
        return status()


def digest(values: Mapping[str, Any] | None = None) -> str:
    """A fingerprint of the values, so two sources can be compared by eye."""
    data = values if values is not None else get().values

    def plain(v: Any) -> Any:
        if isinstance(v, Mapping):
            return {k: plain(x) for k, x in v.items()}
        if isinstance(v, (tuple, list)):
            return [plain(x) for x in v]
        return v

    blob = json.dumps({k: plain(data[k]) for k in FIELDS}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def status() -> dict[str, Any]:
    """Where the names come from: no name is ever part of this answer."""
    reg = get()
    counts = {}
    for field, kind in FIELDS.items():
        value = reg.values[field]
        counts[field] = 1 if kind == "str" and value else (0 if kind == "str" else len(value))
    embedded = _embedded()
    return {
        "source": reg.source,
        "path_configured": bool((os.getenv(REGISTRY_FILE_ENV) or "").strip()),
        "file_present": Path(reg.path).is_file(),
        "schema_version": SCHEMA_VERSION,
        "digest": digest(reg.values),
        "embedded_fallback": embedded is not None,
        "matches_embedded": (digest(_validate(embedded)) == digest(reg.values)) if embedded is not None else None,
        "counts": counts,
        "error": reg.error,
    }


# ── Rules ────────────────────────────────────────────────────────────────────
# Small, data-driven forms of the rules that used to name people inline. Each
# keeps the old rule's exact shape; `self_check` compares them over real names.


def name_key(name: str | None) -> str:
    return " ".join((name or "").strip().lower().split())


def canonical_name_override(key: str) -> str | None:
    """The one display name a normalised name key belongs to, if any."""
    reg = get()
    aliases = reg.values["candidate_name_aliases"]
    if key in aliases:
        return aliases[key]
    for pattern, name in reg.patterns:
        if pattern.search(key):
            return name
    return None


def is_free_service_name(name: str | None) -> bool:
    key = name_key(name)
    if not key:
        return False
    return any(fragment in key for fragment in get().values["free_service_name_fragments"])


def is_low_priority_name_key(key: str) -> bool:
    if not key:
        return False
    return any(fragment in key for fragment in get().values["low_priority_slot_booker_fragments"])


def interview_attendee_names() -> tuple[str, ...]:
    return tuple(get().values["interview_attendee_staff"]) + ("Tool",)


def self_check(names: Iterable[str]) -> dict[str, Any]:
    """Phase 1 proof: old inline rules and registry rules agree on every name.

    Counts only; no name leaves this function.
    """
    try:
        from features import people_registry_defaults as legacy
    except ImportError:
        return {"available": False, "reason": "the embedded rules have been removed (phase 2)"}
    from features import candidate_store

    distinct = sorted({str(n) for n in names if str(n or "").strip()})
    mismatches = {"canonical_candidate_name": 0, "is_free_service_candidate": 0,
                  "is_low_priority_slot_booker": 0, "search_hints": 0}
    for name in distinct:
        if candidate_store.canonical_candidate_name(name) != legacy.legacy_canonical_candidate_name(name):
            mismatches["canonical_candidate_name"] += 1
        if candidate_store.is_free_service_candidate(name) != legacy.legacy_is_free_service_candidate(name):
            mismatches["is_free_service_candidate"] += 1
        if candidate_store.is_low_priority_slot_booker(name) != legacy.legacy_is_low_priority_slot_booker(name):
            mismatches["is_low_priority_slot_booker"] += 1
        for word in legacy.EMBEDDED["candidate_search_hints"]:
            if candidate_store.candidate_matches_search(name, word) != legacy.legacy_candidate_matches_search(name, word):
                mismatches["search_hints"] += 1
    return {
        "available": True,
        "names_checked": len(distinct),
        "mismatches": mismatches,
        "equivalent": not any(mismatches.values()),
    }
