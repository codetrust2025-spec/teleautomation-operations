"""Technical designations, technology stacks and skills: one source of truth.

Everything is defined in `designation_taxonomy.json` beside this module. The
API serves it at /designations/taxonomy, so the dashboard's dropdowns,
filters, exports and analytics labels all read the same file. Adding a
designation, a stack or an alias is an edit to that file alone.

Nothing here decides that a candidate *is* something. The free-text
technology field and a list of skills can only *suggest* a designation, which
`candidate_classification` records as provisional until someone checks it
against the candidate's resume.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Iterable

TAXONOMY_PATH = Path(__file__).with_name("designation_taxonomy.json")

STATUS_VERIFIED = "verified"
STATUS_PROVISIONAL = "provisional"
STATUS_VERIFICATION_REQUIRED = "verification_required"
STATUSES = (STATUS_VERIFIED, STATUS_PROVISIONAL, STATUS_VERIFICATION_REQUIRED)

UNCLASSIFIED = "unclassified"
NOT_RECORDED_STACK = "not_recorded"


class TaxonomyError(ValueError):
    """The taxonomy file contradicts itself."""


def alias_key(text: object) -> str:
    """The comparison key for a label or alias: case, spacing, dots, dashes and
    underscores do not matter ("React.js", "react js", "REACT-JS" are one)."""
    raw = str(text or "").strip().lower()
    raw = raw.replace("_", " ").replace("-", " ").replace(".", " ")
    return " ".join(raw.split())


def _strip_comments(value):
    if isinstance(value, dict):
        return {k: _strip_comments(v) for k, v in value.items() if not str(k).startswith("_")}
    if isinstance(value, list):
        return [_strip_comments(v) for v in value]
    return value


def _validate(data: dict) -> None:
    designations = data.get("designations") or []
    stacks = data.get("stacks") or []
    skills = data.get("skills") or []
    for kind, items in (("designation", designations), ("stack", stacks), ("skill", skills)):
        seen: set[str] = set()
        for item in items:
            ident = str(item.get("id") or "")
            if not re.fullmatch(r"[a-z0-9_]+", ident):
                raise TaxonomyError(f"{kind} id {ident!r} must be lowercase letters, digits and underscores")
            if ident in seen:
                raise TaxonomyError(f"{kind} id {ident!r} is defined twice")
            seen.add(ident)
            if not str(item.get("label") or "").strip():
                raise TaxonomyError(f"{kind} {ident!r} has no label")
    stack_ids = {s["id"] for s in stacks}
    skill_ids = {s["id"] for s in skills}
    if UNCLASSIFIED not in {d["id"] for d in designations}:
        raise TaxonomyError("the 'unclassified' designation is required")
    if NOT_RECORDED_STACK not in stack_ids:
        raise TaxonomyError("the 'not_recorded' stack is required")
    for d in designations:
        if d.get("default_stack") not in stack_ids:
            raise TaxonomyError(f"designation {d['id']!r} names an unknown default stack {d.get('default_stack')!r}")
        offered = d.get("stacks")
        if offered is not None:
            if not isinstance(offered, list) or d["default_stack"] not in offered:
                raise TaxonomyError(f"designation {d['id']!r} must offer its default stack {d['default_stack']!r}")
            for stack_id in offered:
                if stack_id not in stack_ids:
                    raise TaxonomyError(f"designation {d['id']!r} offers an unknown stack {stack_id!r}")
        for rule in d.get("evidence_rules") or []:
            for group in rule.get("all_of") or []:
                for skill in group:
                    if skill not in skill_ids:
                        raise TaxonomyError(f"designation {d['id']!r} rule names an unknown skill {skill!r}")
            for skill in rule.get("none_of") or []:
                if skill not in skill_ids:
                    raise TaxonomyError(f"designation {d['id']!r} rule names an unknown skill {skill!r}")
    for s in stacks:
        for skill in s.get("skills") or []:
            if skill not in skill_ids:
                raise TaxonomyError(f"stack {s['id']!r} names an unknown skill {skill!r}")
    # One free-text technology value must not point at two designations (or
    # two stacks): the provisional reading would depend on file order.
    for kind, items in (("designation", designations), ("stack", stacks)):
        owner: dict[str, str] = {}
        for item in items:
            for alias in item.get("technology_aliases") or []:
                key = alias_key(alias)
                if key in owner and owner[key] != item["id"]:
                    raise TaxonomyError(
                        f"technology alias {alias!r} maps to both {kind}s {owner[key]!r} and {item['id']!r}"
                    )
                owner[key] = item["id"]
    # A designation's label or alias must name only that designation.
    owner = {}
    for d in designations:
        for name in [d["label"], *(d.get("aliases") or [])]:
            key = alias_key(name)
            if key in owner and owner[key] != d["id"]:
                raise TaxonomyError(f"designation name {name!r} belongs to both {owner[key]!r} and {d['id']!r}")
            owner[key] = d["id"]
    skill_owner: dict[str, str] = {}
    for s in skills:
        for name in [s["id"], s["label"], *(s.get("aliases") or [])]:
            key = alias_key(name)
            if key in skill_owner and skill_owner[key] != s["id"]:
                raise TaxonomyError(f"skill name {name!r} belongs to both {skill_owner[key]!r} and {s['id']!r}")
            skill_owner[key] = s["id"]


@lru_cache(maxsize=1)
def _loaded() -> dict:
    data = json.loads(TAXONOMY_PATH.read_text(encoding="utf-8"))
    data = _strip_comments(data)
    _validate(data)
    designations = {d["id"]: d for d in data["designations"]}
    stacks = {s["id"]: s for s in data["stacks"]}
    skills = {s["id"]: s for s in data["skills"]}
    tech_to_designation: dict[str, str] = {}
    for d in data["designations"]:
        for alias in d.get("technology_aliases") or []:
            tech_to_designation[alias_key(alias)] = d["id"]
    tech_to_stack: dict[str, str] = {}
    for s in data["stacks"]:
        for alias in s.get("technology_aliases") or []:
            tech_to_stack[alias_key(alias)] = s["id"]
    designation_names: dict[str, str] = {}
    for d in data["designations"]:
        for name in [d["id"], d["label"], *(d.get("aliases") or [])]:
            designation_names[alias_key(name)] = d["id"]
    stack_names: dict[str, str] = {}
    for s in data["stacks"]:
        for name in [s["id"], s["label"]]:
            stack_names[alias_key(name)] = s["id"]
    skill_names: dict[str, str] = {}
    for s in data["skills"]:
        for name in [s["id"], s["label"], *(s.get("aliases") or [])]:
            skill_names[alias_key(name)] = s["id"]
    return {
        "raw": data,
        "designations": designations,
        "stacks": stacks,
        "skills": skills,
        "tech_to_designation": tech_to_designation,
        "tech_to_stack": tech_to_stack,
        "designation_names": designation_names,
        "stack_names": stack_names,
        "skill_names": skill_names,
        "spelling_variants": dict(data.get("spelling_variants") or {}),
    }


def reload() -> None:
    """Re-read the file (tests; a deploy restarts the process anyway)."""
    _loaded.cache_clear()


def taxonomy() -> dict:
    """The taxonomy as the API serves it (comments removed)."""
    return json.loads(json.dumps(_loaded()["raw"]))


def designation(designation_id: str | None) -> dict | None:
    return _loaded()["designations"].get(str(designation_id or ""))


def stack(stack_id: str | None) -> dict | None:
    return _loaded()["stacks"].get(str(stack_id or ""))


def designation_ids() -> list[str]:
    return list(_loaded()["designations"])


def stack_is_placeholder(stack_id: str | None) -> bool:
    """A stack that says the detail is not recorded ("ServiceNow (modules not
    recorded)"). It stands in until a resume shows the stack, so a verified
    classification never uses one."""
    found = stack(stack_id)
    return not found or "not recorded" in found["label"].lower()


def stacks_for(designation_id: str | None) -> list[str]:
    """The stacks offered when this designation is chosen: its default first,
    then the others it lists, then "Not recorded" (the stack may not be known
    yet). The dashboard offers the same list (designationsApi.stacksFor)."""
    found = designation(designation_id)
    if not found:
        return []
    offered = [s for s in (found.get("stacks") or []) if s != found["default_stack"]]
    out = [found["default_stack"], *offered]
    return out if NOT_RECORDED_STACK in out else [*out, NOT_RECORDED_STACK]


def standard_designation_names() -> list[str]:
    """The precise designation names, in the master's order: what a form offers
    someone choosing a role. Leaves out Unclassified and the designations that
    only hold records the audit could not place (specific=false)."""
    return [
        d["label"] for d in taxonomy()["designations"]
        if d.get("specific") and d["id"] != UNCLASSIFIED
    ]


def stack_ids() -> list[str]:
    return list(_loaded()["stacks"])


def spelling_variants() -> dict[str, str]:
    return dict(_loaded()["spelling_variants"])


def designation_label(designation_id: str | None) -> str:
    found = designation(designation_id)
    if found:
        return found["label"]
    ident = str(designation_id or "").strip()
    return f"Unknown designation ({ident})" if ident else designation(UNCLASSIFIED)["label"]


def stack_label(stack_id: str | None) -> str:
    found = stack(stack_id)
    if found:
        return found["label"]
    ident = str(stack_id or "").strip()
    return f"Unknown stack ({ident})" if ident else stack(NOT_RECORDED_STACK)["label"]


def designation_from_name(text: object) -> str | None:
    """A designation id from its id, label or one of its aliases, else None."""
    return _loaded()["designation_names"].get(alias_key(text))


def stack_from_name(text: object) -> str | None:
    return _loaded()["stack_names"].get(alias_key(text))


def from_technology(technology: object) -> dict:
    """What the free-text technology field alone suggests.

    Returns {"designation_id": id | None, "stack_id": id | None}. A value the
    taxonomy does not list (or lists only as a stack, such as "Azure") gives no
    designation: the field is too thin to say whether "Azure" means a data
    engineer, a DevOps engineer or an administrator.
    """
    key = alias_key(technology)
    loaded = _loaded()
    # A designation's own name reads as that designation: a candidate added
    # from the designation list stores it as their technology.
    designation_id = loaded["tech_to_designation"].get(key) or loaded["designation_names"].get(key)
    stack_id = loaded["tech_to_stack"].get(key)
    if designation_id and not stack_id:
        stack_id = loaded["designations"][designation_id]["default_stack"]
    return {"designation_id": designation_id, "stack_id": stack_id}


def split_skills(skills: Iterable[str] | str | None) -> list[str]:
    if skills is None:
        return []
    if isinstance(skills, str):
        parts = re.split(r"[,;\n|•]+", skills)
    else:
        parts = [str(s) for s in skills]
    return [p.strip() for p in parts if p and p.strip()]


def normalise_skills(skills: Iterable[str] | str | None) -> list[str]:
    """Skill names as the taxonomy spells them, unknown ones kept as typed.

    Duplicates (by spelling-insensitive key) are dropped; order is kept.
    """
    names = _loaded()["skill_names"]
    skills_by_id = _loaded()["skills"]
    out: list[str] = []
    seen: set[str] = set()
    for raw in split_skills(skills):
        skill_id = names.get(alias_key(raw))
        label = skills_by_id[skill_id]["label"] if skill_id else raw[:60]
        key = skill_id or alias_key(label)
        if key in seen:
            continue
        seen.add(key)
        out.append(label)
    return out[:40]


def skill_ids(skills: Iterable[str] | str | None) -> set[str]:
    names = _loaded()["skill_names"]
    return {names[k] for k in (alias_key(s) for s in split_skills(skills)) if k in names}


def suggest_from_skills(skills: Iterable[str] | str | None) -> str | None:
    """The designation a set of skills points to, by the evidence rules.

    The rule with the most required groups wins, then file order, so a
    resume listing Java, Spring Boot and React is a Java Full Stack Developer
    rather than a React.js Developer. A suggestion is provisional: it says what
    to check, not what the candidate is.
    """
    have = skill_ids(skills)
    if not have:
        return None
    best: tuple[int, int, str] | None = None
    for index, d in enumerate(_loaded()["raw"]["designations"]):
        for rule in d.get("evidence_rules") or []:
            groups = rule.get("all_of") or []
            if not groups:
                continue
            if not all(have & set(group) for group in groups):
                continue
            if have & set(rule.get("none_of") or []):
                continue
            score = (len(groups), -index, d["id"])
            if best is None or score > best:
                best = score
    return best[2] if best else None


def canonical_technology(tech: object) -> str:
    """Group spelling variants of the free-text technology field (React Js vs
    React JS). Display and grouping only: the stored value is never rewritten."""
    raw = str(tech or "").strip()
    if not raw:
        return "Unspecified"
    return spelling_variants().get(alias_key(raw), raw)
