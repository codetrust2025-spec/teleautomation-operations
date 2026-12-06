"""Re-group every candidate's Mail Alerts history into employment processes, and record it.

Mail Alerts groups a candidate's companies into employment processes on every
read (core.employment_process, through core.recruitment_mail_store), so old
mail and new mail are grouped by the same rules without a rewrite. What this
script does is record that grouping in the ledger (`employment_process_members`,
migration 042), writing one audit entry (`recruitment_audit_log`) for each
company recorded, moved to another process, or released:

    python -m scripts.reprocess_employment_processes            # dry run: what would be recorded
    python -m scripts.reprocess_employment_processes --apply    # record it

The mail worker runs the same sync every ten minutes, so new mail is recorded
as it arrives; the first run after deploying records the whole history. Safe
to repeat: an unchanged grouping writes nothing. No alert, company name or
classification is read for writing, changed or deleted.
"""
from __future__ import annotations

import argparse
import json
import sys

from core import recruitment_mail_store as store


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="record the grouping (default: report only)")
    args = parser.parse_args(argv)
    store.clear_resolved_companies()
    report = store.sync_employment_processes(dry_run=not args.apply)
    print(json.dumps(report, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
