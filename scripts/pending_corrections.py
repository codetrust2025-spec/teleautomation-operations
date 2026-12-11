"""Owner-approved corrections from the 11 Oct 2026 audit. Dry run unless --apply.

Run inside the operations-api container:

    docker exec -i -w /app -e PYTHONPATH=/app teleautomation-production-operations-api-1 \\
        python - --item F < scripts/pending_corrections.py                    # dry run
    ... python - --item F --apply --confirm 12 < scripts/pending_corrections.py  # apply

Every item prints exactly what it would change (before -> after) and how many
records. --apply writes only with the item letter AND --confirm equal to that
count, so a plan that moved since it was approved refuses to run. Writes go
through the store's own functions (the same ones the dashboard uses), never by
editing storage directly. Nothing is deleted: a resume copy or orphan file is
moved to the `_superseded` history folder, an alert is dismissed (kept), a test
screenshot keeps its record and state and gains a note. Payment amounts are not
an item here: they need the owner's figures.

Items (the records are named on the command line, never in this file):
  K  dismiss "Booking blocked" mail alerts raised before --before (default 2026-09-19)
  F  --name NAME --from-email OLD --to-email NEW   (every row of that candidate)
  C1 --name NAME --proof-sha PREFIX [PREFIX ...]     note those proofs as test screenshots (state unchanged)
  C2 --name NAME --utr UTR                          confirm that proof's receiver as the company (verifies it)
  J  archive identical stored resume copies and orphan resume files to history
  B  --row NAME --cancel | --date YYYY-MM-DD        a slot dated 2027 or later
  E  --name NAME --phone NUMBER                     every row of that candidate holding another number
  N1 post verified company/referrer payments that never reached the ledger (one credit per transaction)
  DUP one interview booked twice (the shared booking rule): merge the copies into one canonical booking --
     attendance, feedback, payments, screenshots, notes and history all kept, nothing deleted; --apply needs
     --backup PATH; --show-ids prints booking ids; same-time pairs judged different are listed as REVIEW;
     a copy with its own outcome or payment is left to the owner; --name NAME shows that person's
     bookings and groups only

Prints names, dates and counts only (DUP adds booking ids with --show-ids), no secrets.
"""
from __future__ import annotations

import argparse
import os
import re
import sys

REVIEWER = "owner-approved 2026-10-11"
TEST_IMAGE_NOTE = "TEST / DEMO screenshot - not a real payment (owner review, 11 Oct 2026)"


def _cs():
    from features import candidate_store as cs
    return cs


def _rows(cs):
    return cs._load(force=True).get("candidates") or []


def _named(rows, name):
    want = " ".join(str(name or "").lower().split())
    if not want:
        raise SystemExit("--name is required for this item")
    return [r for r in rows if " ".join(str(r.get("name") or "").lower().split()) == want]


# ── each item returns a list of (description, apply_fn) ──────────────────────

def item_k(cs, args):
    from core import recruitment_mail_store as store
    vis, params = store.notification_visibility_sql()
    with store.get_connection() as conn, conn.cursor() as cur:
        cur.execute("""SELECT id, created_at, candidate_email, COALESCE(booking_block_reason_code,'')
                       FROM mail_monitoring_notifications
                       WHERE dismissed_at IS NULL AND booking_status IN ('Blocked','Processing Failed')
                         AND created_at < %s AND (""" + vis + ") ORDER BY created_at", [args.before, *params])
        found = cur.fetchall()
    return [(f"dismiss alert {str(at)[:16]} {email} {code}",
             lambda nid=nid: store.update_notification(nid, "dismiss", reviewer=REVIEWER,
                                                       notes="Historical blocked alert dismissed on owner approval; evidence kept."))
            for nid, at, email, code in found]


def item_f(cs, args):
    if not args.from_email or not args.to_email:
        raise SystemExit("F needs --from-email and --to-email")
    old = args.from_email.strip().lower()
    rows = [r for r in _named(_rows(cs), args.name) if str(r.get("email") or "").strip().lower() == old]
    return [(f"{r.get('name')} slot {r.get('date') or '-'}: email {r.get('email')} -> {args.to_email}",
             lambda cid=r["id"]: cs.update_candidate(cid, {"email": args.to_email}))
            for r in rows]


def item_c1(cs, args):
    shas = tuple(s.lower() for s in (args.proof_sha or []) if len(s) >= 8)
    if not shas:
        raise SystemExit("C1 needs --proof-sha with at least 8 characters each")
    out = []
    for r in _named(_rows(cs), args.name):
        for p in r.get("payment_proofs") or []:
            if str(p.get("sha256") or "").lower().startswith(shas) and p.get("note") != TEST_IMAGE_NOTE:
                out.append((f"{r.get('name')} slot {r.get('date') or '-'}: proof {str(p.get('sha256'))[:8]} "
                            f"({p.get('verification_state')}) note {p.get('note')!r} -> {TEST_IMAGE_NOTE!r}",
                            lambda cid=r["id"], pid=p["id"]: cs.update_proof_note(cid, pid, TEST_IMAGE_NOTE)))
    return out


def item_c2(cs, args):
    if not args.utr:
        raise SystemExit("C2 needs --utr")
    out = []
    for r in _named(_rows(cs), args.name):
        for p in r.get("payment_proofs") or []:
            if p.get("verification_state") == "INCOMPLETE_PAYMENT_EVIDENCE" and str(p.get("utr_number")) == args.utr:
                out.append((f"{r.get('name')} slot {r.get('date') or '-'}: Rs {p.get('verified_amount')} UTR {p.get('utr_number')} "
                            f"receiver {p.get('receiver_name')!r} {p.get('receiver_upi_id')!r}: INCOMPLETE -> confirmed company receiver",
                            lambda cid=r["id"], pid=p["id"]: cs.confirm_proof_receiver(
                                cid, pid, receiver_type="company", receiver_name=str(p.get("receiver_name") or ""),
                                reason="The masked UPI on the screenshot is the company's registered account; the app caption "
                                       "after the handle blocked the automatic match (fixed in 5de6936).",
                                reviewer=REVIEWER)))
    return out


def item_j(cs, args):
    rows = _rows(cs)
    by_digest = {}
    for r in rows:
        for it in r.get("resumes") or []:
            if cs._resume_file_present(str(r.get("id")), it):
                by_digest.setdefault(cs._resume_digest(str(r.get("id")), it), []).append((r, it))
    out = []
    for copies in by_digest.values():
        if len(copies) < 2:
            continue
        copies.sort(key=lambda pair: str(pair[1].get("uploaded_at") or ""))
        for r, it in copies[:-1]:  # the newest copy stays the active one
            out.append((f"{r.get('name')}: archive copy uploaded {str(it.get('uploaded_at'))[:16]} "
                        f"({it.get('original_name') or it.get('filename')}); newest copy stays",
                        lambda cid=r["id"], rid=it.get("id"): _archive_resume(cs, cid, rid)))
    referenced = {(str(r.get("id")), str(it.get("filename") or "")) for r in rows for it in (r.get("resumes") or [])}
    history = {(str(r.get("id")), str(h.get("filename") or "")) for r in rows for h in (r.get("resume_history") or [])}
    if os.path.isdir(cs.RESUMES_DIR):
        for folder in sorted(os.listdir(cs.RESUMES_DIR)):
            path = os.path.join(cs.RESUMES_DIR, folder)
            if not os.path.isdir(path):
                continue
            for fn in sorted(os.listdir(path)):
                if fn != cs.SUPERSEDED_RESUME_DIR and (folder, fn) not in referenced and (folder, fn) not in history \
                        and os.path.isfile(os.path.join(path, fn)):
                    out.append((f"orphan file ({os.path.getsize(os.path.join(path, fn))} bytes, no record) -> history folder",
                                lambda path=path, fn=fn: _archive_file(cs, path, fn)))
    return out


def _archive_file(cs, folder, filename):
    archive = os.path.join(folder, cs.SUPERSEDED_RESUME_DIR)
    os.makedirs(archive, exist_ok=True)
    target = os.path.join(archive, filename)
    if os.path.exists(target):
        raise RuntimeError("an archived file with that name already exists; nothing moved")
    os.replace(os.path.join(folder, filename), target)
    return target


def _archive_resume(cs, cid, rid):
    """Move one resume record to the row's history, then its file to `_superseded`.

    The record moves first, in a single-row patch: if that fails nothing has
    moved. If the file move then fails, the history record still names it and
    the file stays where it was (still referenced, never orphaned)."""
    from datetime import datetime, timezone

    seen = {}

    def change(row):
        resumes = list(row.get("resumes") or [])
        gone = [it for it in resumes if it.get("id") == rid]
        if len(gone) != 1:
            raise RuntimeError("the resume record moved since the dry run; nothing changed")
        record = dict(gone[0])
        record["superseded_at"] = datetime.now(timezone.utc).isoformat()
        record["superseded_reason"] = "identical copy archived on owner approval (11 Oct 2026)"
        record["archived_file"] = os.path.join(cs.SUPERSEDED_RESUME_DIR, str(record.get("filename") or ""))
        seen["filename"] = str(record.get("filename") or "")
        return {"resumes": [it for it in resumes if it.get("id") != rid],
                "resume_history": list(row.get("resume_history") or []) + [record]}

    row = cs._patch_row_fields(cid, change)
    if row is None:
        return None
    folder = os.path.join(cs.RESUMES_DIR, str(cid))
    if seen.get("filename") and os.path.isfile(os.path.join(folder, seen["filename"])):
        _archive_file(cs, folder, seen["filename"])
    return row


def _far_rows(cs, name):
    return [r for r in _rows(cs) if str(r.get("name") or "").strip().lower() == name.strip().lower()
            and str(r.get("date") or "")[:4] >= "2027"]


def item_b(cs, args):
    if not args.row or not (args.cancel or args.date):
        raise SystemExit("B needs --row NAME and --cancel or --date YYYY-MM-DD")
    out = []
    for r in _far_rows(cs, args.row):
        if args.cancel:
            out.append((f"{r.get('name')} {r.get('date')} {r.get('time')}: mark cancelled (date and history kept)",
                        lambda cid=r["id"]: cs.set_interview_attendance(cid, status="cancelled", remark="Mis-dated booking cancelled on owner approval (11 Oct 2026)",
                                                                        by=REVIEWER, allow_future=True)))
        else:
            out.append((f"{r.get('name')} {r.get('date')} -> {args.date}", lambda cid=r["id"]: cs.update_candidate(cid, {"date": args.date})))
    return out


def item_e(cs, args):
    if not args.phone:
        raise SystemExit("E needs --phone NUMBER")
    want = cs.candidate_phone_identity(args.phone)
    return [(f"{r.get('name')} {r.get('interview_round')} {r.get('date')}: phone {r.get('phone')} -> {args.phone}",
             lambda cid=r["id"]: cs.update_candidate(cid, {"phone": args.phone}))
            for r in _named(_rows(cs), args.name) if cs.candidate_phone_identity(r.get("phone")) != want]


def _digits(value):
    return re.sub(r"\D", "", str(value or ""))


def item_n1(cs, args):
    """Verified payments the ledger never credited (12 Oct audit, item N1).

    Found by transaction: a proof already linked to an entry, or whose UTR or
    payment already has one, is skipped. Profile bookings copy one receipt onto
    every booking row, so each transaction is posted once and every row
    carrying it is linked. The ledger writer's idempotency keys make a re-run a
    no-op."""
    from features import payment_verification_engine as pve

    entries = pve.ledger_entries()
    posted_refs = {_digits(e.get("external_transaction_id")) for e in entries} - {""}
    posted_payments = {e.get("payment_id") for e in entries if e.get("payment_id")}
    groups = {}
    for r in _rows(cs):
        for p in r.get("payment_proofs") or []:
            if p.get("verification_state") not in ("VERIFIED_COMPANY_PAYMENT", "VERIFIED_REFERRER_PAYMENT"):
                continue
            ref = _digits(p.get("utr_number") or p.get("transaction_id"))
            if p.get("ledger_entry_id") or (ref and ref in posted_refs) or p.get("payment_id") in posted_payments:
                continue
            groups.setdefault(ref or str(p.get("sha256") or p.get("id")), []).append((r, p))
    out = []
    for key, holders in sorted(groups.items(), key=lambda kv: str(kv[1][0][1].get("uploaded_at") or "")):
        holders.sort(key=lambda rp: str(rp[0].get("created_at") or ""))
        r, p = holders[0]

        def apply(r=r, p=p, holders=holders):
            links = pve.credit_confirmed_payment(
                p, source_module="owner_approved_backfill", candidate_id=str(r["id"]),
                entity_name=str(r.get("name") or ""), referrer_id=str(r.get("reference") or ""),
                payment_scope=str(p.get("payment_scope") or "")
                or ("ROUND" if r.get("service_type") == "round_wise" else "PROFILE"),
            )
            if not links.get("ledger_entry_id"):
                return None
            for row, proof in holders:
                cs.link_proof_to_ledger(str(row["id"]), str(proof["id"]), links)
            return links

        out.append((f"{r.get('name')} Rs {p.get('verified_amount')} UTR ...{key[-4:]} paid {str(p.get('uploaded_at') or '')[:10]} "
                    f"({p.get('verification_state')}): post the credit to the ledger; link {len(holders)} row(s)", apply))
    return out


OUTCOME_STATUSES = {"attended", "not_attended", "re_service"}


DUP_BY = "duplicate reconciliation (owner request, 11 Dec 2026)"


def _ident(args, row):
    return f" [{row.get('id')}]" if getattr(args, "show_ids", False) else ""


def _describe(cs, args, r):
    return (f"{cs.interview_booking_source(r) or 'booking'} created {str(r.get('created_at') or '')[:16]}"
            f"{_ident(args, r)}: {cs.row_interview_attendance_status(r) or 'pending'}, "
            f"company {r.get('interview_company') or '-'}, round {r.get('interview_round') or '-'}, "
            f"ends {r.get('time_end') or '-'}, phone {'yes' if r.get('phone') else 'none'}, "
            f"invite {'yes' if r.get('interview_calendar_uid') or r.get('interview_source_message_id') else 'none'}")


def _review_pairs(cs, args, rows):
    """Same name, same day and start, judged two interviews: listed, never merged."""
    by_slot = {}
    for r in rows:
        key = (" ".join(str(r.get("name") or "").lower().split()), str(r.get("date") or "")[:10],
               cs.normalise_interview_clock(r.get("time") or ""))
        if all(key):
            by_slot.setdefault(key, []).append(r)
    for (name, day, start), members in sorted(by_slot.items()):
        for i, a in enumerate(members):
            for b in members[i + 1:]:
                if cs.bookings_hold_one_interview(a, b):
                    continue
                da, db = cs._booking_descriptor(a), cs._booking_descriptor(b)
                why = ("different person (phone or email)" if cs._identities_conflict(a, b)
                       else "different interview (company, round, end time, type or calendar event)"
                       if not cs.same_interview(da, db) else "nothing beyond the name ties them")
                print(f"REVIEW {a.get('name')} {day} {start}: kept as two bookings -- {why}\n"
                      f"         {_describe(cs, args, a)}\n         {_describe(cs, args, b)}")


def item_dup(cs, args):
    """Standing bookings that hold one interview twice.

    Grouped by the rule every booking path enforces (`annotate_duplicate_bookings`:
    one person -- phone, or a full name nothing contradicts and the interview
    corroborates -- and `same_interview`). The booking kept is the one with a
    recorded outcome, else the earliest created. Each other one is merged into
    it by `reconcile_duplicate_booking`: the kept booking keeps its attendance,
    feedback, payments, notes and screenshots and gains what it lacks from the
    copy; the copy keeps every field, names the booking kept and leaves every
    roster and counter. Nothing is deleted. Groups where a copy holds its own
    outcome or payment are left to the owner, with the reason."""
    every = _rows(cs)
    rows = [dict(r) for r in every if cs.slot_still_stands(r)]
    cs.annotate_duplicate_bookings(rows)
    groups = {}
    for r in rows:
        if r.get("duplicate_count"):
            groups.setdefault(r.get("duplicate_of") or r.get("id"), []).append(r)
    if getattr(args, "name", None):
        # One person's whole booking history, and only their groups: the
        # evidence for "why was this booked twice" (creation order, sources,
        # phone, company, invite identity), standing or not.
        mine = {r.get("id") for r in _named(every, args.name)}
        for r in sorted(_named(every, args.name), key=lambda r: (str(r.get("date") or ""), str(r.get("time") or ""),
                                                                 str(r.get("created_at") or ""))):
            if not r.get("date"):
                continue
            state = ("reconciled into " + str(r.get("duplicate_of_booking_id"))) if r.get("duplicate_of_booking_id") \
                else "standing" if cs.slot_still_stands(r) else "not standing"
            print(f"PERSON {r.get('name')} {str(r.get('date'))[:10]} {r.get('time')}-{r.get('time_end') or ''} "
                  f"({state}) {_describe(cs, args, r)}")
        groups = {k: v for k, v in groups.items() if any(m.get("id") in mine for m in v)}
        rows = [r for r in rows if r.get("id") in mine]
    out = []
    for members in groups.values():
        members.sort(key=lambda r: (r.get("duplicate_rank") or 0))
        with_outcome = [r for r in members if cs.row_interview_attendance_status(r) in OUTCOME_STATUSES]
        head = f"{members[0].get('name')} {members[0].get('date')} {members[0].get('time')}"
        print(f"GROUP  {head}: {len(members)} bookings of one interview")
        for r in members:
            print(f"         {_describe(cs, args, r)}")
        if len({cs.row_interview_attendance_status(r) for r in with_outcome}) > 1:
            print(f"OWNER  {head}: copies carry different outcomes -- left for your decision")
            continue
        keep = with_outcome[0] if with_outcome else members[0]
        for r in members:
            if r is keep:
                continue
            reason = cs.duplicate_merge_refusal(keep, r)
            if reason:
                print(f"OWNER  {head}: {reason} -- left for your decision")
                continue
            out.append((f"{r.get('name')} {r.get('date')} {r.get('time')} {r.get('interview_round') or ''}: merge the "
                        f"{cs.interview_booking_source(r) or 'booking'} created {str(r.get('created_at') or '')[:16]}"
                        f"{_ident(args, r)} into the {cs.interview_booking_source(keep) or 'booking'} created "
                        f"{str(keep.get('created_at') or '')[:16]}{_ident(args, keep)} "
                        f"({cs.row_interview_attendance_status(keep) or 'pending'})",
                        lambda kid=keep["id"], cid=r["id"]: cs.reconcile_duplicate_booking(kid, cid, by=DUP_BY)))
    _review_pairs(cs, args, rows)
    return out


def write_backup(cs, path: str) -> int:
    """Every stored row, as it is now, to `path` (refuses to overwrite)."""
    import json
    if os.path.exists(path):
        raise SystemExit(f"refused: {path} already exists")
    data = cs._load(force=True)
    rows = list(data.get("candidates") or [])
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "x", encoding="utf-8") as handle:
        json.dump({"taken_at": cs._now_iso(), "candidates": rows}, handle, ensure_ascii=False)
    with open(path, encoding="utf-8") as handle:
        if len(json.load(handle).get("candidates") or []) != len(rows):
            raise SystemExit("refused: the backup does not read back whole")
    return len(rows)


ITEMS = {"K": item_k, "F": item_f, "C1": item_c1, "C2": item_c2, "J": item_j, "B": item_b, "E": item_e, "N1": item_n1,
         "DUP": item_dup}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--item", required=True, choices=sorted(ITEMS))
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--confirm", type=int)
    ap.add_argument("--row"), ap.add_argument("--cancel", action="store_true"), ap.add_argument("--date"), ap.add_argument("--phone")
    ap.add_argument("--name"), ap.add_argument("--from-email"), ap.add_argument("--to-email"), ap.add_argument("--utr")
    ap.add_argument("--proof-sha", nargs="+"), ap.add_argument("--before", default="2026-09-19")
    ap.add_argument("--show-ids", action="store_true", help="print booking ids (DUP)")
    ap.add_argument("--backup", help="DUP --apply: write every stored row here first (required)")
    args = ap.parse_args(argv)
    cs = _cs()
    fn = ITEMS[args.item]
    changes = fn(cs, args)
    for text, _ in changes:
        print(("APPLY  " if args.apply else "WOULD  ") + text)
    print(f"item {args.item}: {len(changes)} change(s)")
    if not args.apply:
        return 0
    if args.confirm != len(changes):
        print(f"refused: --confirm {args.confirm} does not match the {len(changes)} change(s) planned now; nothing written")
        return 2
    if args.item == "DUP":
        if not args.backup:
            print("refused: DUP --apply needs --backup PATH (every stored row is written there first); nothing written")
            return 2
        print(f"BACKUP {write_backup(cs, args.backup)} rows written to {args.backup}")
    for text, apply in changes:
        try:
            result = apply()
        except ValueError as exc:
            print(f"REFUSED ({exc}) at: {text}; earlier changes in this run stand")
            return 1
        if result is None:
            print(f"FAILED (no row/record returned) at: {text}; earlier changes in this run stand")
            return 1
    print(f"done: {len(changes)} change(s) written")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
