"""Phase 1 only: the values and inline rules the code carried until now.

`features.people_registry` falls back to these when its file is missing, and
writes them to the file at start-up; `people_registry.self_check` compares the
legacy rules below with the registry-driven ones over the stored names.

Phase 2 deletes this module: the names then exist only in the private registry
file on the Operations data volume.
"""

from __future__ import annotations

EMBEDDED = {
    "schema_version": 1,
    "profile_closure_admin_reference": "Thrilok",
    "default_slot_booker_reference": "Ravinder",
    "handler_payout_excluded_reference_keys": [
        "ravinder"
    ],
    "handler_reference_presets": [
        "Charan",
        "Ravinder"
    ],
    "merge_preferred_reference": "Ravinder",
    "merge_preferred_reference_name_keys": [
        "keerthana",
        "satyanarayana",
        "adivi satyanarayana"
    ],
    "public_slot_booker_names": [
        "Ravali",
        "Gangadhar",
        "Raja Gopal",
        "Vaishnavi",
        "Adivi Satyanarayana",
        "Manu",
        "Keerthana",
        "Ram Charan M S",
        "Abilash Perla",
        "Gopichand",
        "KALESHWAR",
        "Thummala Karunakar",
        "Shailaja"
    ],
    "public_slot_booking_excluded": [
        "Farhana"
    ],
    "interview_attendee_staff": [
        "Nikhila",
        "Bhavana"
    ],
    "default_interview_attendee": "Bhavana",
    "candidate_name_aliases": {
        "perla abhilash": "Abilash Perla",
        "abhilash perla": "Abilash Perla",
        "abilash perla": "Abilash Perla",
        "ram charan m s": "Ram Charan M S",
        "ram charan ms": "Ram Charan M S",
        "reddy charan m s": "Ram Charan M S",
        "ganguli1433": "Gangadhar",
        "ganguli": "Gangadhar"
    },
    "candidate_name_patterns": [
        {
            "pattern": "^(?=.*perla)(?=.*(?:abhilash|abilash))",
            "name": "Abilash Perla"
        },
        {
            "pattern": "^(?=.*(?:ram charan|reddy charan))(?=.*(?:m s| ms$))",
            "name": "Ram Charan M S"
        }
    ],
    "candidate_search_hints": {
        "satya": [
            "satyanarayana",
            "adivi"
        ],
        "keerthana": [
            "keerthana"
        ],
        "keethana": [
            "keerthana"
        ],
        "farha": [
            "farhana"
        ],
        "farhana": [
            "farhana"
        ],
        "gangadhar": [
            "gangadhar",
            "gangadhara"
        ],
        "ganguli": [
            "gangadhar",
            "gangadhara"
        ],
        "ravali": [
            "ravali"
        ],
        "data": [
            "kaleshwar"
        ],
        "manu": [
            "manu"
        ],
        "charan": [
            "ram charan",
            "reddy charan"
        ],
        "abhilash": [
            "abilash",
            "perla"
        ],
        "perla": [
            "abilash",
            "perla"
        ],
        "gopi": [
            "gopichand"
        ],
        "gopichand": [
            "gopichand"
        ],
        "karunakar": [
            "karunakar",
            "thummala"
        ],
        "vaishnavi": [
            "vaishnavi"
        ],
        "raja": [
            "raja gopal"
        ]
    },
    "free_service_name_fragments": [
        "keerthana",
        "satyanarayana"
    ],
    "low_priority_slot_booker_fragments": [
        "keerthana",
        "satyanarayana",
        "raja gopal"
    ],
    "company_payment_receiver_names": [
        "J Ravinder",
        "Jollu Ravinder",
        "J RAVINDER",
        "JOLLU RAVINDER",
        "Ravinder MLR",
        "Interview support",
        "Hyd Job"
    ],
    "payment_prompt_payee_example": "Jollu Ravinder"
}


def _key(name: str) -> str:
    return " ".join((name or "").strip().lower().split())


def _title_case_name(name: str) -> str:
    words = (name or "").strip().split()
    out = []
    for w in words:
        if len(w) == 1 or (len(w) == 2 and w.endswith(".")):
            out.append(w.upper())
        else:
            out.append(w[0].upper() + w[1:].lower())
    return " ".join(out)


def legacy_canonical_candidate_name(name: str) -> str:
    """`canonical_candidate_name` as it was, inline rules included."""
    raw = str(name).strip() if name is not None else ""
    if not raw:
        return ""
    key = _key(raw)
    if key in EMBEDDED["candidate_name_aliases"]:
        return EMBEDDED["candidate_name_aliases"][key]
    if "perla" in key and ("abhilash" in key or "abilash" in key):
        return "Abilash Perla"
    if ("ram charan" in key or "reddy charan" in key) and ("m s" in key or key.endswith(" ms")):
        return "Ram Charan M S"
    return _title_case_name(raw)


def legacy_is_free_service_candidate(name: str) -> bool:
    key = _key(name)
    if not key:
        return False
    return "keerthana" in key or "satyanarayana" in key


def legacy_is_low_priority_slot_booker(name: str) -> bool:
    key = _key(legacy_canonical_candidate_name(name))
    if not key:
        return False
    if "keerthana" in key:
        return True
    if "satyanarayana" in key:
        return True
    if "raja gopal" in key:
        return True
    return False


def legacy_candidate_matches_search(name: str, query: str) -> bool:
    hints_table = EMBEDDED["candidate_search_hints"]
    q = (query or "").strip().lower()
    if not q:
        return True
    n = _key(name)
    if not n:
        return False
    if q in n:
        return True
    hints = hints_table.get(q)
    if hints:
        return any(h in n for h in hints)
    for part in q.split():
        if len(part) < 2:
            continue
        if part in n:
            return True
        part_hints = hints_table.get(part)
        if part_hints and any(h in n for h in part_hints):
            return True
    return False
