# Moving the candidate name tables out of the code

`features/candidate_store.py` and `features/handler_expenses.py` branch on real
people's names. They are the last personal data in the repository after the
fixture cleanup, and unlike a fixture they cannot simply be renamed: each one
decides something about live rows.

This is the design for moving them into the Operations data layer. It was
deferred on 2026-09-17 and **carried out from 2026-12-15** at the owner's
request (see the decisions at the end), as the people registry:
`features/people_registry.py`.

## What is actually in there

| Where | What it holds | What it decides |
| --- | --- | --- |
| `_CANDIDATE_NAME_ALIASES` + the inline rules in `canonical_candidate_name` | name variants → one display name | whether two rows are one person; drives merging, the roster, pending works |
| `_CANDIDATE_SEARCH_HINTS` | 18 nicknames → name fragments | free-text search on the candidates page |
| `is_free_service_candidate` | two first names | whether a client payment is expected at all |
| `is_low_priority_slot_booker` | three names | who can take a slot another candidate holds |
| the Tool/Data-Analyst defaults near `_persist_tool_attendee` | two names | attendee and technology written onto slots |
| `PROFILE_CLOSURE_ADMIN_REFERENCE` | one referrer name | earnings scope and the closure bonus, in five places |
| `HANDLER_PAYOUT_EXCLUDED_REF_KEYS` | one reference key | which reference is excluded from handler payout |
| `handler_expenses` spelling normaliser | one name in three casings | which expense rows belong to which referrer |

Every one is a *rule about a person*, not a label: renaming them in place would
change what production does to that person's rows.

## Why the obvious version is unsafe

Lift the tables into `<OPERATIONS_DATA_DIR>/candidate_naming.json`, import them
instead, ship. If the file is missing or misspelt on the day of the deploy,
nothing errors: `canonical_candidate_name` starts returning the raw name,
merging stops, one person becomes two rows on the roster, a complimentary
candidate starts being chased for payment, and a referrer's earnings scope
quietly changes. The failure is silent and it is about money.

## The design

**Phase 1 — read from the file, keep the table as the fallback.**

A new `features/candidate_naming_registry.py` loads the JSON from
`CANDIDATE_NAMING_REGISTRY_FILE`, or `<OPERATIONS_DATA_DIR>/candidate_naming.json`,
with the same shape as the table above. `candidate_store` asks the registry
first and falls back to the embedded table, and the registry reports which
source answered. `/version` (or the admin health payload) carries
`naming_registry: "file" | "embedded"`.

Nothing about behaviour changes in phase 1, because the file is deployed with
exactly the current values. Rollback is redeploying the previous image.

**Phase 2 — remove the embedded table.**

Only once the health signal has read `"file"` across a restart, and the file is
in the volume backup. After this the fallback is gone, so a missing file must
fail loudly: the loader raises at import rather than returning empty. A store
that cannot say who a candidate is must not serve a roster that quietly says
they are two people.

## How equivalence is proved, without publishing the names

A golden test that is a digest table, not a name list:

```python
# tests/test_candidate_naming_equivalence.py
for digest, expected in GOLDEN.items():          # sha256(name) -> sha256(canonical)
    assert sha256(canonical_candidate_name(NAMES[digest])) == expected
```

`GOLDEN` is generated once, inside the production container, over every
distinct `name` in `candidates_store` — the real input set, which is the only
set that matters — and committed as digests. `NAMES` is supplied at run time
from the same place the registry is. In CI, where neither exists, the test
skips loudly the way the Postgres tests do; on the host it is a one-command
check that phase 2 changed nothing.

Add to it the three functions that decide money —
`is_free_service_candidate`, the payout exclusion, the closure-bonus scope —
compared before and after over the same input set.

## What must not move

Stored rows. Every candidate row already holds its canonical display name as
data; the registry decides what *new* writes canonicalise to, not what old rows
say. The migration touches no row, so historical references, earnings history
and audit rows keep meaning exactly what they meant.

## Rollback

| Phase | Failure | Recovery |
| --- | --- | --- |
| 1 | file absent or malformed | fallback answers; health says `embedded`; fix the file |
| 1 | wrong values in the file | redeploy previous image, or correct the file — no row was written differently unless a name was canonicalised during the window |
| 2 | file absent | the service refuses to start; restore from the volume backup and restart |
| 2 | wrong values | restore the file; re-run the equivalence check before serving |

The window where a wrong file could write wrong data is the time between the
deploy and the check. Keep it short by running the equivalence check against
the running container immediately after each phase.

## Cost and benefit, plainly

The benefit is that the repository stops naming real candidates and referrers
in code. The cost is a two-phase deploy, a golden fixture that has to be
regenerated whenever the real set of names changes, and a new way for the
service to fail at start-up.

Nobody outside the team can act on these names: they are first names attached
to no contact detail, in a file that also explains what they are. The fixture
cleanup removed the addresses, phone numbers and meeting links that made the
old data a dossier. So this is worth doing when the naming tables are next
touched for a functional reason — not as a security emergency.

## Decision, 2026-09-17: deferred

Re-checked against today's code: all eight tables are still there, unchanged,
and the design above still describes them accurately.

Deferred anyway, for one reason that does not go away with more care:

**Phase 1 removes nothing.** It reads the values from a file and keeps the
embedded table as the fallback, so every name stays in the repository exactly
as it is now. The exposure only changes at Phase 2, and Phase 2's precondition
is a golden equivalence fixture generated from the real candidate names plus a
config file deployed to the volume. So the whole cost lands before any benefit
does, and the benefit at the end is removing first names that carry no contact
details -- the addresses, phone numbers, resumes and meeting links that made the
old fixtures a dossier are already gone, and a CI guard keeps them gone.

Against that: Phase 2 adds a new way for production to fail at start-up, over
data that decides whether two rows are one person and whether a candidate is
charged.

What would change this answer: one of these tables needing a functional edit
anyway (a new alias, a new free-service candidate), an outside contributor
gaining repository access, or a decision to rewrite history -- at which point
doing this in the same window costs almost nothing extra.

## Decision, 2026-12-15: carried out

The owner asked for personal information to leave the code, without changing
business logic and without rewriting history. Done as designed, with three
changes found while doing it:

- **Wider than the eight tables.** The registry
  (`<OPERATIONS_DATA_DIR>/people_registry.json`, or `PEOPLE_REGISTRY_FILE`;
  mode 0600, on the backed-up data volume) also holds the default slot
  booker, the Reference presets, the public slot-booker lists, the interview
  attendees and their default, the merge rule's preferred referrer, the
  company payee aliases (`COMPANY_PAYMENT_RECEIVER_NAMES` still overrides
  them) and the payment prompt's example payee. The dashboard's attendee
  lists come from the server on the interviews read it already makes.
- **Seeded, not hand-deployed.** Phase 1 writes the file at start-up from the
  embedded values when it is missing, and never overwrites it, so no one
  copies names onto the host by hand.
- **A live self-check instead of committed digests.**
  `GET /api/people-registry/status` (payroll administrator; counts and a
  digest, never names) says which source answered, whether it equals the
  embedded values, and replays every stored candidate name through the
  registry rules and the old inline rules (kept verbatim in
  `features/people_registry_defaults.py`), counting disagreements. Phase 2
  deletes that module once the check reads `file`, equal, zero mismatches in
  production; from then a missing or malformed file stops the service at
  start-up, and the host's release check rolls the release back.

**Phase 2, same day.** With production reading `file`, equal to the embedded
values and zero mismatches over every stored name, the embedded values and
the old inline rules were deleted. `main.py` now calls
`people_registry.require()` at start-up: no file, or a malformed one, and the
service does not start, so the host's release check restores the previous
release (for this change that is phase 1, which still works without the
file). Tests read the synthetic `tests/fixtures/people_registry.json`, which
keeps the real registry's shape and relationships (the owner is the default
booker, the payout exclusion and the merge preference) with invented names.

To change a rule about a person now, edit the file on the volume as the
service user (it is mode 0600; keep a copy of the old one). The service reads
it once per process, so the change takes effect at the next release through
`teleautomation-deploy`, which verifies it. A rollback restores the image,
not the file: if the service will not start, put the old copy back. `GET /api/people-registry/status` then
shows the new digest.

Names already in git history stay there: rewriting history needs its own
approval.
