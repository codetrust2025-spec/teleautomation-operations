"""Each candidate's technical designation, technology stack and skills.

Stored beside the candidate records (migration 043), never inside them: a
classification can be recorded, corrected or verified without touching a
booking, a payment, an earning, the interview history or the candidate's own
free-text `technology`, which keeps exactly what was entered.

How a record's classification is decided, in order:

1. A stored classification (from review, or from an approved import of a
   resume audit) -- with its status: verified, provisional or
   verification_required.
2. Otherwise the technology field, read through the taxonomy's
   technology aliases -- always *provisional*, because a field such as
   "React JS" says what a lead was booked for, not what the resume shows.
3. Otherwise "Unclassified (verification required)".

Nothing is ever verified automatically. Verifying is a person's decision,
recorded with who made it, when, and the evidence they used.

Rows are keyed by the candidate record id. Duplicate records of one person are
neither merged nor deleted: each keeps its own classification, and unique
counts group them by phone identity (`person_key`).
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import datetime, timezone
from typing import Iterable

from core.config import DATA_DIR
from features import designation_taxonomy as taxonomy

log = logging.getLogger(__name__)

_FILE = os.path.join(DATA_DIR, "candidate_classifications.json")
_TTL_SECONDS = 15.0
_lock = threading.RLock()
_cache: dict[str, dict] | None = None
_cache_at = 0.0

EVIDENCE_SOURCES = (
    "resume",            # the candidate's own resume: experience, projects, skills
    "review",            # a person's decision in the dashboard
    "resume_filename",   # only the file name of a resume (often lost)
    "technology_field",  # only the free-text technology field
    "audit_import",      # an approved import of a resume audit
)

BASIS_EXPERIENCE = "experience"
BASIS_TARGET = "target"
BASES = (BASIS_EXPERIENCE, BASIS_TARGET)

ROW_FIELDS = (
    "designation_id", "designation", "designation_basis", "designation_display", "designation_family", "designation_specific",
    "technology_stack_id", "technology_stack", "secondary_skills",
    "classification_status", "classification_status_label", "classification_source",
    "classification_note", "classification_updated_at", "classification_updated_by",
    "classification_verified_at", "classification_verified_by",
    "classification_technology_changed", "technology_canonical",
)


class ClassificationError(ValueError):
    """A classification the taxonomy or the rules do not allow."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _use_postgres() -> bool:
    from core.db.connection import use_postgres

    return use_postgres()


# ── Storage ────────────────────────────────────────────────────────────────

def _pg_rows() -> dict[str, dict]:
    from core.db.connection import get_connection

    out: dict[str, dict] = {}
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT candidate_id, designation_id, stack_id, secondary_skills, status, evidence, "
            "source_technology, note, updated_by, updated_at, verified_by, verified_at, basis "
            "FROM candidate_classifications"
        )
        for row in cur.fetchall():
            out[str(row[0])] = {
                "candidate_id": str(row[0]),
                "designation_id": row[1] or "",
                "stack_id": row[2] or "",
                "secondary_skills": list(row[3] or []),
                "status": row[4],
                "evidence": dict(row[5] or {}),
                "source_technology": row[6] or "",
                "note": row[7] or "",
                "updated_by": row[8] or "",
                "updated_at": row[9].isoformat() if hasattr(row[9], "isoformat") else (row[9] or ""),
                "verified_by": row[10] or "",
                "verified_at": row[11].isoformat() if hasattr(row[11], "isoformat") else (row[11] or ""),
                "basis": row[12] or BASIS_EXPERIENCE,
            }
    return out


def _json_doc() -> dict:
    try:
        with open(_FILE, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            data.setdefault("classifications", {})
            data.setdefault("history", [])
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"classifications": {}, "history": []}


def _json_write(doc: dict) -> None:
    os.makedirs(os.path.dirname(_FILE), exist_ok=True)
    tmp = _FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
    os.replace(tmp, _FILE)


def stored_all(*, force: bool = False) -> dict[str, dict]:
    """Every stored classification by candidate id (cached briefly).

    A read failure (before migration 043 has run, say) answers with nothing
    stored, so every record falls back to its provisional reading instead of
    the page failing.
    """
    global _cache, _cache_at
    now = time.monotonic()
    with _lock:
        if not force and _cache is not None and now - _cache_at < _TTL_SECONDS:
            return _cache
        try:
            rows = _pg_rows() if _use_postgres() else dict(_json_doc()["classifications"])
        except Exception:
            log.exception("Could not read candidate classifications")
            rows = {}
        _cache, _cache_at = rows, now
        return rows


def invalidate() -> None:
    global _cache
    with _lock:
        _cache = None


def stored(candidate_id: str) -> dict | None:
    return stored_all().get(str(candidate_id or ""))


def history(candidate_id: str) -> list[dict]:
    cid = str(candidate_id or "")
    if _use_postgres():
        from core.db.connection import get_connection

        with get_connection() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT action, before, after, changed_by, changed_at FROM candidate_classification_history "
                "WHERE candidate_id=%s ORDER BY changed_at DESC, id DESC",
                (cid,),
            )
            return [
                {
                    "action": r[0], "before": r[1], "after": r[2], "changed_by": r[3],
                    "changed_at": r[4].isoformat() if hasattr(r[4], "isoformat") else r[4],
                }
                for r in cur.fetchall()
            ]
    items = [h for h in _json_doc()["history"] if h.get("candidate_id") == cid]
    return list(reversed(items))


def _write(record: dict, *, action: str, by: str) -> None:
    cid = record["candidate_id"]
    before = stored_all(force=True).get(cid)
    if _use_postgres():
        from core.db.connection import get_connection

        with get_connection() as conn, conn.cursor() as cur:
            cur.execute(
                """INSERT INTO candidate_classifications (
                       candidate_id, designation_id, stack_id, secondary_skills, status, evidence,
                       source_technology, note, updated_by, updated_at, verified_by, verified_at, basis)
                   VALUES (%s,%s,%s,%s::jsonb,%s,%s::jsonb,%s,%s,%s,NOW(),%s,%s,%s)
                   ON CONFLICT (candidate_id) DO UPDATE SET
                       designation_id=EXCLUDED.designation_id, stack_id=EXCLUDED.stack_id,
                       secondary_skills=EXCLUDED.secondary_skills, status=EXCLUDED.status,
                       evidence=EXCLUDED.evidence, source_technology=EXCLUDED.source_technology,
                       note=EXCLUDED.note, updated_by=EXCLUDED.updated_by, updated_at=NOW(),
                       verified_by=EXCLUDED.verified_by, verified_at=EXCLUDED.verified_at,
                       basis=EXCLUDED.basis""",
                (
                    cid, record["designation_id"], record["stack_id"],
                    json.dumps(record["secondary_skills"]), record["status"],
                    json.dumps(record["evidence"]), record["source_technology"], record["note"],
                    by, record.get("verified_by") or None, record.get("verified_at") or None,
                    record.get("basis") or BASIS_EXPERIENCE,
                ),
            )
            cur.execute(
                "INSERT INTO candidate_classification_history (candidate_id, action, before, after, changed_by) "
                "VALUES (%s,%s,%s::jsonb,%s::jsonb,%s)",
                (cid, action, json.dumps(before) if before else None, json.dumps(record), by),
            )
    else:
        with _lock:
            doc = _json_doc()
            saved = dict(record, updated_by=by, updated_at=_now())
            doc["classifications"][cid] = saved
            doc["history"].append({
                "candidate_id": cid, "action": action, "before": before, "after": saved,
                "changed_by": by, "changed_at": _now(),
            })
            _json_write(doc)
    invalidate()


# ── Rules ──────────────────────────────────────────────────────────────────

def _validated(
    candidate_id: str,
    *,
    designation_id: str,
    stack_id: str = "",
    secondary_skills: Iterable[str] | str | None = None,
    status: str,
    evidence: dict | None = None,
    note: str = "",
    source_technology: str = "",
    basis: str = "",
) -> dict:
    cid = str(candidate_id or "").strip()
    if not cid:
        raise ClassificationError("A candidate id is required")
    found = taxonomy.designation(designation_id)
    if not found:
        raise ClassificationError(f"Unknown designation {designation_id!r}")
    stack_id = str(stack_id or "").strip() or found["default_stack"]
    if not taxonomy.stack(stack_id):
        raise ClassificationError(f"Unknown technology stack {stack_id!r}")
    if status not in taxonomy.STATUSES:
        raise ClassificationError(f"Unknown status {status!r}")
    evidence = dict(evidence or {})
    source = str(evidence.get("source") or "review")
    if source not in EVIDENCE_SOURCES:
        raise ClassificationError(f"Unknown evidence source {source!r}")
    evidence["source"] = source
    basis = str(basis or BASIS_EXPERIENCE).strip()
    if basis not in BASES:
        raise ClassificationError(f"Unknown designation basis {basis!r}")
    if basis == BASIS_TARGET and status == taxonomy.STATUS_VERIFIED:
        raise ClassificationError(
            "A target designation is the role the candidate is aiming for, not one the resume shows: "
            "it cannot be verified"
        )
    if status == taxonomy.STATUS_VERIFIED:
        # A verified designation is a specific one, read from the resume.
        if not found.get("specific"):
            raise ClassificationError(
                f"{found['label']} names an area, not a confirmed role: it cannot be verified. "
                "Choose the specific designation the resume shows."
            )
        if source not in ("resume", "review", "audit_import"):
            raise ClassificationError(
                "A classification is verified only from the resume, not from the technology field or a file name"
            )
        if taxonomy.stack_is_placeholder(stack_id):
            raise ClassificationError(
                f"{taxonomy.stack_label(stack_id)} is a placeholder: a verified classification names the "
                "stack the resume shows. Choose it before verifying."
            )
    return {
        "candidate_id": cid,
        "designation_id": found["id"],
        "stack_id": stack_id,
        "secondary_skills": taxonomy.normalise_skills(secondary_skills),
        "status": status,
        "evidence": evidence,
        "source_technology": str(source_technology or ""),
        "note": str(note or "")[:1000],
        "basis": basis,
    }


def set_classification(
    candidate_id: str,
    *,
    designation_id: str,
    stack_id: str = "",
    secondary_skills: Iterable[str] | str | None = None,
    status: str,
    evidence: dict | None = None,
    note: str = "",
    source_technology: str = "",
    basis: str = "",
    by: str,
    action: str = "set",
) -> dict:
    """Record a classification (and its history entry). Returns what was stored."""
    if not str(by or "").strip():
        raise ClassificationError("Who made the change is required")
    record = _validated(
        candidate_id, designation_id=designation_id, stack_id=stack_id,
        secondary_skills=secondary_skills, status=status, evidence=evidence,
        note=note, source_technology=source_technology, basis=basis,
    )
    if status == taxonomy.STATUS_VERIFIED:
        previous = stored(record["candidate_id"]) or {}
        same = previous.get("status") == taxonomy.STATUS_VERIFIED and previous.get("designation_id") == record["designation_id"]
        record["verified_by"] = previous.get("verified_by") if same else by
        record["verified_at"] = previous.get("verified_at") if same else _now()
    else:
        record["verified_by"] = ""
        record["verified_at"] = ""
    _write(record, action=action, by=by)
    return stored(record["candidate_id"]) or record


def verify(candidate_id: str, *, by: str, note: str = "", resume_id: str = "", source_technology: str = "",
           row: dict | None = None, record: dict | None = None) -> dict:
    """Confirm the classification the record currently shows, from the resume.

    `record` is what the row shows when it has no record of its own (its
    profile candidate's, `candidate_store.classification_record`)."""
    previous = stored(candidate_id) or record or {}
    current = resolve(row or {"id": candidate_id}, previous or None)
    evidence = {"source": "resume"}
    if resume_id:
        evidence["resume_id"] = str(resume_id)
    return set_classification(
        candidate_id,
        designation_id=current["designation_id"],
        stack_id=current["technology_stack_id"],
        secondary_skills=previous.get("secondary_skills") or [],
        status=taxonomy.STATUS_VERIFIED,
        evidence=evidence,
        note=note or previous.get("note") or "",
        source_technology=source_technology,
        basis=previous.get("basis") or BASIS_EXPERIENCE,
        by=by,
        action="verify",
    )


# ── Add / Edit candidate ───────────────────────────────────────────────────

def form_problem(form: dict | None) -> str:
    """Why the designation fields of Add / Edit candidate cannot be saved, or "".

    Checked before the candidate is saved, so a bad value never leaves a saved
    candidate without the classification the operator chose.
    """
    form = form or {}
    designation_id = str(form.get("designation_id") or "").strip()
    if not designation_id:
        return ""
    found = taxonomy.designation(designation_id)
    if not found:
        return f"Unknown designation {designation_id!r}"
    stack_id = str(form.get("stack_id") or "").strip()
    if stack_id and not taxonomy.stack(stack_id):
        return f"Unknown technology stack {stack_id!r}"
    return ""


def apply_form(candidate_id: str, form: dict | None, *, by: str, admin: bool,
               source_technology: str = "", current: dict | None = None) -> dict | None:
    """Record the designation, stack and skills chosen in Add / Edit candidate.

    What is saved here is never verified: verifying stays an administrator's
    decision from the resume (`verify`). The fields as they were opened change
    nothing, so a verified record saved unchanged stays verified. Changing a
    verified record is for an administrator; it then becomes provisional again.
    `current` is the record the row shows (its own, or its profile
    candidate's); by default the row's own.
    Returns what was stored, or None when nothing changed.
    """
    form = form or {}
    designation_id = str(form.get("designation_id") or "").strip()
    if not designation_id:
        return None
    problem = form_problem(form)
    if problem:
        raise ClassificationError(problem)
    found = taxonomy.designation(designation_id)
    stack_id = str(form.get("stack_id") or "").strip() or found["default_stack"]
    skills = taxonomy.normalise_skills(form.get("secondary_skills"))
    previous = (current if current is not None else stored(candidate_id)) or {}
    basis = str(form.get("basis") or previous.get("basis") or BASIS_EXPERIENCE)
    if previous and (
        previous.get("designation_id"), previous.get("stack_id"),
        list(previous.get("secondary_skills") or []), previous.get("basis") or BASIS_EXPERIENCE,
    ) == (found["id"], stack_id, skills, basis):
        return None
    if previous.get("status") == taxonomy.STATUS_VERIFIED and not admin:
        raise ClassificationError(
            "This designation is verified from the resume: only an administrator can change it."
        )
    status = taxonomy.STATUS_PROVISIONAL if found.get("specific") else taxonomy.STATUS_VERIFICATION_REQUIRED
    return set_classification(
        candidate_id, designation_id=found["id"], stack_id=stack_id, secondary_skills=skills,
        status=status, evidence={"source": "review"}, note=previous.get("note") or "",
        source_technology=source_technology, basis=basis, by=by, action="candidate_form",
    )


# ── Reading a record ───────────────────────────────────────────────────────

def resolve(row: dict, record: dict | None = None) -> dict:
    """The classification a candidate record shows (see the module docstring)."""
    cid = str((row or {}).get("id") or "")
    technology = str((row or {}).get("technology") or "")
    record = record if record is not None else (stored_all().get(cid) if cid else None)
    if record:
        designation_id = record.get("designation_id") or taxonomy.UNCLASSIFIED
        found = taxonomy.designation(designation_id)
        status = record.get("status") or taxonomy.STATUS_PROVISIONAL
        if not found:
            # A designation removed from the taxonomy since: shown, never hidden.
            status = taxonomy.STATUS_VERIFICATION_REQUIRED
        stack_id = record.get("stack_id") or (found or {}).get("default_stack") or taxonomy.NOT_RECORDED_STACK
        source = (record.get("evidence") or {}).get("source") or "review"
        skills = list(record.get("secondary_skills") or [])
        changed = bool(
            record.get("source_technology")
            and taxonomy.alias_key(record.get("source_technology")) != taxonomy.alias_key(technology)
        )
        basis = record.get("basis") or BASIS_EXPERIENCE
        meta = {
            "classification_note": record.get("note") or "",
            "classification_updated_at": record.get("updated_at") or "",
            "classification_updated_by": record.get("updated_by") or "",
            "classification_verified_at": record.get("verified_at") or "",
            "classification_verified_by": record.get("verified_by") or "",
        }
    else:
        auto = taxonomy.from_technology(technology)
        designation_id = auto["designation_id"] or taxonomy.UNCLASSIFIED
        found = taxonomy.designation(designation_id)
        stack_id = auto["stack_id"] or taxonomy.NOT_RECORDED_STACK
        status = taxonomy.STATUS_PROVISIONAL if auto["designation_id"] else taxonomy.STATUS_VERIFICATION_REQUIRED
        source = "technology_field" if technology.strip() else "none"
        skills = []
        changed = False
        basis = BASIS_EXPERIENCE
        meta = {k: "" for k in (
            "classification_note", "classification_updated_at", "classification_updated_by",
            "classification_verified_at", "classification_verified_by",
        )}
    if found and not found.get("specific") and status == taxonomy.STATUS_VERIFIED:
        status = taxonomy.STATUS_VERIFICATION_REQUIRED
    status_label = next(
        (s["label"] for s in taxonomy.taxonomy()["statuses"] if s["id"] == status), status
    )
    label = taxonomy.designation_label(designation_id)
    return {
        "designation_id": designation_id,
        "designation": label,
        "designation_basis": basis,
        # For exports and plain-text places: a target role says so.
        "designation_display": f"{label} (target role)" if basis == BASIS_TARGET else label,
        "designation_family": (found or {}).get("family") or "Unclassified",
        "designation_specific": bool((found or {}).get("specific")),
        "technology_stack_id": stack_id,
        "technology_stack": taxonomy.stack_label(stack_id),
        "secondary_skills": skills,
        "classification_status": status,
        "classification_status_label": status_label,
        "classification_source": source,
        "classification_technology_changed": changed,
        "technology_canonical": taxonomy.canonical_technology(technology),
        **meta,
    }


def latest_of(candidate_ids: Iterable[str]) -> dict | None:
    """The most recently recorded classification among these record ids, or None.

    A profile candidate's interview slots are separate stored rows, and the
    Candidates page shows the newest of them (`_collapse_profile_candidates`).
    A classification is recorded on the row listed at the time, so the
    person's other slot rows -- and a slot booked later -- read it from here.
    """
    every = stored_all()
    found = [every[i] for i in candidate_ids if i in every]
    if not found:
        return None
    return max(found, key=lambda record: str(record.get("updated_at") or ""))


def row_fields(row: dict, record: dict | None = None) -> dict:
    """The computed fields a candidate row carries. Never written to the row.

    `record` is the classification to show when the row has none of its own
    (its profile group's, see `latest_of`)."""
    try:
        return resolve(row, record)
    except Exception:
        log.exception("Could not classify candidate %s", (row or {}).get("id"))
        return {}


def person_key(row: dict) -> str:
    """One key per person across duplicate records: the phone identity when
    there is one, else the normalised name, else the record id."""
    from features.candidate_store import candidate_phone_identity

    phone = candidate_phone_identity(row.get("phone"))
    if phone:
        return f"phone:{phone}"
    name = " ".join(str(row.get("name") or "").strip().lower().split())
    if name:
        return f"name:{name}"
    return f"id:{row.get('id')}"


def summary(rows: list[dict]) -> dict:
    """Counts by designation, stack and status: records and unique people.

    `rows` are candidate rows already carrying `row_fields`. A person whose
    duplicate records disagree is counted under each designation they hold
    (and listed in `conflicts`), never silently under one.
    """
    by_designation: dict[str, dict] = {}
    by_stack: dict[str, dict] = {}
    by_status: dict[str, dict] = {}
    people_designations: dict[str, set[str]] = {}
    for row in rows:
        fields = row if "designation_id" in row else {**row, **row_fields(row)}
        pkey = person_key(row)
        did = fields["designation_id"]
        people_designations.setdefault(pkey, set()).add(did)
        for bucket, key, label in (
            (by_designation, did, fields["designation"]),
            (by_stack, fields["technology_stack_id"], fields["technology_stack"]),
            (by_status, fields["classification_status"], fields["classification_status_label"]),
        ):
            item = bucket.setdefault(key, {"id": key, "label": label, "records": 0, "_people": set()})
            item["records"] += 1
            item["_people"].add(pkey)
        if fields.get("designation_basis") == BASIS_TARGET:
            by_designation[did].setdefault("_target", set()).add(pkey)
        if did in by_designation:
            st = by_designation[did].setdefault("_status", {})
            st[fields["classification_status"]] = st.get(fields["classification_status"], set()) | {pkey}

    def _ranked(bucket: dict) -> list[dict]:
        items = []
        for item in bucket.values():
            out = {"id": item["id"], "label": item["label"], "records": item["records"], "people": len(item["_people"])}
            if "_status" in item:
                out["people_by_status"] = {k: len(v) for k, v in item["_status"].items()}
                out["target_people"] = len(item.get("_target") or ())
            items.append(out)
        return sorted(items, key=lambda i: (-i["people"], -i["records"], i["label"].lower()))

    conflicts = sorted(k for k, v in people_designations.items() if len(v) > 1)
    statuses = _ranked(by_status)
    return {
        "records": len(rows),
        "people": len(people_designations),
        "by_designation": _ranked(by_designation),
        "by_stack": _ranked(by_stack),
        "by_status": statuses,
        # A person whose records sit in two statuses is counted in each.
        "people_by_status": {status: 0 for status in taxonomy.STATUSES} | {i["id"]: i["people"] for i in statuses},
        "people_with_conflicting_designations": len(conflicts),
    }


# ── Importing an approved audit ────────────────────────────────────────────

def _seed_entries(seed: dict) -> list[dict]:
    if not isinstance(seed, dict) or not isinstance(seed.get("entries"), list):
        raise ClassificationError('The import must be {"entries": [...]}')
    return seed["entries"]


def import_preview(seed: dict, rows: list[dict]) -> dict:
    """What importing `seed` would change, without changing anything.

    `rows` are every candidate record (test records included), so the preview
    accounts for each one: proposed by the seed, already classified, or left
    to the automatic provisional reading. A verified stored classification is
    never overwritten by an import; it is reported as a conflict instead.
    """
    by_id = {str(r.get("id")): r for r in rows}
    current = stored_all(force=True)
    proposals: dict[str, dict] = {}
    problems: list[dict] = []
    for index, entry in enumerate(_seed_entries(seed)):
        ids = [str(i) for i in (entry.get("candidate_ids") or [])]
        if not ids:
            problems.append({"entry": index, "problem": "no candidate ids"})
            continue
        for cid in ids:
            if cid in proposals:
                problems.append({"entry": index, "candidate_id": cid, "problem": "listed twice"})
                continue
            if cid not in by_id:
                problems.append({"entry": index, "candidate_id": cid, "problem": "no such candidate record"})
                continue
            try:
                proposals[cid] = _validated(
                    cid,
                    designation_id=entry.get("designation_id"),
                    stack_id=entry.get("stack_id") or "",
                    secondary_skills=entry.get("secondary_skills"),
                    status=entry.get("status") or taxonomy.STATUS_PROVISIONAL,
                    evidence={**(entry.get("evidence") or {}), "source": (entry.get("evidence") or {}).get("source") or "audit_import"},
                    note=entry.get("note") or "",
                    source_technology=by_id[cid].get("technology") or "",
                    basis=entry.get("basis") or "",
                )
            except ClassificationError as exc:
                problems.append({"entry": index, "candidate_id": cid, "problem": str(exc)})
    changes: list[dict] = []
    for cid, row in by_id.items():
        before = resolve(row, current.get(cid))
        proposal = proposals.get(cid)
        if proposal is None:
            changes.append({
                "candidate_id": cid, "action": "unchanged",
                "reason": "stored classification kept" if cid in current else "not in the import: automatic provisional reading",
                "before": _brief(before), "after": _brief(before),
            })
            continue
        after = resolve(row, proposal)
        existing = current.get(cid)
        if existing and existing.get("status") == taxonomy.STATUS_VERIFIED and (
            existing.get("designation_id") != proposal["designation_id"]
            or existing.get("stack_id") != proposal["stack_id"]
        ):
            changes.append({"candidate_id": cid, "action": "conflict",
                            "reason": "already verified differently; not overwritten",
                            "before": _brief(before), "after": _brief(after)})
            continue
        same = existing and all(existing.get(k) == proposal[k] for k in (
            "designation_id", "stack_id", "secondary_skills", "status", "note", "basis"))
        changes.append({
            "candidate_id": cid,
            "action": "unchanged" if same else ("update" if existing else "create"),
            "reason": "already recorded" if same else "",
            "before": _brief(before), "after": _brief(after),
        })
    counted = {c["action"]: 0 for c in changes}
    for c in changes:
        counted[c["action"]] += 1
    return {
        "records": len(by_id),
        "accounted_for": len(changes),
        "proposed": len(proposals),
        "actions": counted,
        "problems": problems,
        "changes": sorted(changes, key=lambda c: (c["action"], c["candidate_id"])),
        "_proposals": proposals,
    }


def _brief(resolved: dict) -> dict:
    return {
        "designation_id": resolved["designation_id"],
        "designation": resolved["designation"],
        "basis": resolved["designation_basis"],
        "technology_stack": resolved["technology_stack"],
        "status": resolved["classification_status"],
        "secondary_skills": resolved["secondary_skills"],
    }


def import_apply(seed: dict, rows: list[dict], *, by: str) -> dict:
    """Apply an import whose preview was reviewed. Problems stop it entirely."""
    preview = import_preview(seed, rows)
    if preview["problems"]:
        raise ClassificationError(f"The import has {len(preview['problems'])} problem(s); nothing was applied")
    applied = 0
    for change in preview["changes"]:
        if change["action"] not in ("create", "update"):
            continue
        proposal = preview["_proposals"][change["candidate_id"]]
        set_classification(
            change["candidate_id"],
            designation_id=proposal["designation_id"],
            stack_id=proposal["stack_id"],
            secondary_skills=proposal["secondary_skills"],
            status=proposal["status"],
            evidence=proposal["evidence"],
            note=proposal["note"],
            source_technology=proposal["source_technology"],
            basis=proposal["basis"],
            by=by,
            action="import",
        )
        applied += 1
    result = {k: v for k, v in preview.items() if not k.startswith("_")}
    result["applied"] = applied
    return result


def set_file_for_tests(path: str | None) -> None:
    """Point the JSON store at `path` (tests only)."""
    global _FILE
    _FILE = path or os.path.join(DATA_DIR, "candidate_classifications.json")
    invalidate()
