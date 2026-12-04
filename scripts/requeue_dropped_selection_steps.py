"""Re-read mails Prompt 12 dropped that are really selection steps. Dry run unless --apply.

Run inside the operations-api container:

    docker exec -i -w /app -e PYTHONPATH=/app teleautomation-production-operations-api-1 \\
        python - < scripts/requeue_dropped_selection_steps.py                    # dry run
    ... python - --apply --confirm N < scripts/requeue_dropped_selection_steps.py  # apply

Until 29 Nov 2026 a mail the details reader called an interview, and Prompt 12
called OTHER, was discarded (ignore_reason PROMPT12_OTHER) -- even when it was
an employer asking for pre-joining documents or starting BGV (Capgemini,
27 Nov). New mail is now filed under that step. This finds the dropped mails
whose own subject, body and attachments assert such a step, by the same rules,
and puts them back on the automatic AI retry queue, so the live pipeline reads
them again with the fix. Nothing else is touched: no alert is written here, no
booking or stage changes. --apply writes only when --confirm equals the
dry-run count. Prints dates, companies and subjects only.
"""
from __future__ import annotations

import argparse

STEPS = {"BACKGROUND_VERIFICATION", "DOCUMENT_VERIFICATION", "POST_SELECTION_ONBOARDING", "HR_CONFIRMATION"}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--confirm", type=int)
    args = parser.parse_args(argv)

    from core.db.connection import get_connection
    from core import recruitment_mail_store as store
    from services.recruitment_semantics import classify_context

    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT id, subject, sender_email, sent_at, coalesce(nullif(body_text,''), html_body_text, '') AS body
                 FROM mailbox_messages
                WHERE processing_status='AUTO_IGNORE' AND ignore_reason='PROMPT12_OTHER'
                  AND coalesce(message_direction,'') NOT ILIKE 'out%%'
                ORDER BY sent_at""")
        rows = [dict(zip([c[0] for c in cur.description], r)) for r in cur.fetchall()]

    chosen = []
    for row in rows:
        attachments = [{**item, "text": item.get("extracted_text") or ""}
                       for item in store.attachments_for_message(row["id"], include_text=True)]
        context = classify_context(row["subject"] or "", row["body"] or "", sender_email=row["sender_email"] or "",
                                   sent_at=row["sent_at"], attachments=attachments)
        steps = STEPS & {str(t).upper() for t in context.get("asserted_transitions") or []}
        if steps:
            chosen.append((row, sorted(steps)))

    print(f"Dropped as PROMPT12_OTHER: {len(rows)}; asserting a selection step: {len(chosen)}")
    for row, steps in chosen:
        print(f"  {str(row['sent_at'])[:16]}  {row['id'][:8]}  {','.join(steps):28}  "
              f"{(row['sender_email'] or '').split('@')[-1]:28}  {(row['subject'] or '')[:70]}")
    if not args.apply:
        print("Dry run. Re-run with --apply --confirm", len(chosen))
        return 0
    if args.confirm != len(chosen):
        print(f"Refusing: --confirm {args.confirm} does not match {len(chosen)}.")
        return 1
    with get_connection() as conn, conn.cursor() as cur:
        for row, _ in chosen:
            cur.execute(
                """UPDATE mailbox_messages SET previous_processing_status=processing_status,
                     processing_status='AI_RETRY_PENDING', ai_retry_after=now(), ai_lease_expires_at=NULL,
                     reprocessed_at=now(), reprocessing_reason='PROMPT12_OTHER_SELECTION_STEP_29NOV', updated_at=now()
                   WHERE id=%s AND processing_status='AUTO_IGNORE' AND ignore_reason='PROMPT12_OTHER'""",
                (row["id"],))
    print(f"Queued {len(chosen)} for automatic re-reading.")
    return 0


if __name__ == "__main__":
    import sys
    raise SystemExit(main(sys.argv[1:]))
