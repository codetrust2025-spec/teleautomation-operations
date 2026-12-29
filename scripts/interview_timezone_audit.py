"""Audit stored interview bookings for times converted to IST wrongly. Read-only.

Input is a JSON file read from production through the signed-in API, never
the database directly:

    {"slots": [...], "mail": [...]}

* `slots` -- `/candidates/interviews/monitor` rows: id, name, date, time,
  time_end, src (interview_booking_source), stz (interview_source_timezone),
  msg (interview_source_message_id), cal (interview_calendar_uid).
* `mail` -- `/api/mail-monitoring/export?format=json` records: nid, mid, bid
  (booking_id), subject, cand, at, and the body's text around every clock time
  and zone word.

Every check uses `services.interview_timezones`, the code production runs:

* An AI booking from a mail: the stored IST slot is turned back into the clock
  the mail was read in (its recorded source zone), and the zone the mail
  writes beside that clock decides whether the conversion was right.
* A booking made on the Slot Booking form: its invite is a screenshot, so it
  is compared with the same candidate's mails, looking for a non-IST time
  booked at its unconverted clock (the TCS failure).

Nothing is written anywhere but the output files.

    python scripts/interview_timezone_audit.py audit_input.json report.md
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services import interview_timezones as zones  # noqa: E402

IST = ZoneInfo("Asia/Kolkata")


def _hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _ist_start(slot: dict) -> datetime | None:
    try:
        day = date.fromisoformat(str(slot.get("date") or "")[:10])
        hour, minute = (int(part) for part in str(slot.get("time") or "")[:5].split(":"))
    except ValueError:
        return None
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=IST)


def _name_tokens(value: str) -> set[str]:
    return {token for token in re.findall(r"[a-z]+", str(value or "").lower()) if len(token) > 2}


def _same_person(slot_name: str, mail_name: str) -> bool:
    first, second = _name_tokens(slot_name), _name_tokens(mail_name)
    return bool(first and second) and len(first & second) >= min(2, len(first), len(second))


def audit_ai_booking(slot: dict, mail: dict | None) -> dict:
    """Was this mail-booked slot converted from the zone the mail wrote?"""
    start = _ist_start(slot)
    recorded = zones.read_zone(slot.get("stz") or "")
    row = {"id": slot["id"], "name": slot["name"], "booked_ist": f"{slot['date']} {slot['time']}",
           "recorded_zone": slot.get("stz") or "", "company": slot.get("company") or "",
           "mail": (mail or {}).get("subject", "")[:90]}
    if start is None:
        return {**row, "verdict": "unreadable_slot"}
    if slot.get("cal") and not mail:
        return {**row, "verdict": "calendar_tzid", "detail": "zone from the invitation's TZID; no mail text"}
    if not recorded.resolved:
        return {**row, "verdict": "no_recorded_zone"}
    source = start.astimezone(recorded.zone)
    source_minutes = source.hour * 60 + source.minute
    row["source_clock"] = f"{source.date()} {_hhmm(source_minutes)} {recorded.label}"
    if not mail:
        return {**row, "verdict": "no_mail_text", "detail": "not in the Mail Alerts export"}
    text = f"{mail.get('subject') or ''}\n{mail.get('body') or ''}"
    if not str(mail.get("body") or "").strip():
        row["detail"] = "the export holds no body for this mail (calendar or HTML-only)"
    beside = zones.find_zone(text, at=source_minutes, on=source.date())
    row["quote"] = zones.quote(text, at=source_minutes)[:120]
    if beside.problem == zones.NOT_FOUND:
        # The booked IST clock written in the mail as India time: right, whatever
        # zone label was recorded (a calendar's own UTC, say).
        ist_minutes = start.hour * 60 + start.minute
        as_ist = zones.find_zone(text, at=ist_minutes, on=start.date())
        if as_ist.resolved and as_ist.is_ist:
            row["quote"] = zones.quote(text, at=ist_minutes)[:120]
            return {**row, "verdict": "correct", "written_zone": as_ist.label}
        written = zones.find_zone(text, on=source.date())
        if written.resolved and not zones.same_zone(written, recorded, on=source.date()):
            return {**row, "verdict": "suspect", "detail": f"clock not found as written; the mail writes {written.label}"}
        return {**row, "verdict": "clock_not_in_text"}
    if beside.resolved:
        if zones.same_zone(beside, recorded, on=source.date()):
            return {**row, "verdict": "correct", "written_zone": beside.label}
        right = zones.convert_to_ist(source.date(), _hhmm(source_minutes), zone=beside)
        return {**row, "verdict": "WRONG", "written_zone": beside.label,
                "correct_ist": f"{right.ist_date} {right.ist_start}"}
    if beside.problem == zones.MISSING:
        verdict = "bare_time_assumed_ist" if recorded.is_ist else "bare_time_assumed_other"
        return {**row, "verdict": verdict}
    return {**row, "verdict": f"ambiguous_written ({beside.problem})", "detail": beside.detail}


def audit_form_booking(slot: dict, mails: list[dict]) -> list[dict]:
    """A form booking at a mail's non-IST clock, unconverted, for the same person."""
    start = _ist_start(slot)
    if start is None:
        return []
    found = []
    booked_minutes = start.hour * 60 + start.minute
    for mail in mails:
        if not _same_person(slot["name"], mail.get("cand") or ""):
            continue
        try:
            sent = datetime.fromisoformat(str(mail.get("at") or "").replace("Z", "+00:00"))
        except ValueError:
            sent = None
        if sent and not (start - timedelta(days=45) <= sent.astimezone(IST) <= start + timedelta(days=1)):
            continue
        text = f"{mail.get('subject') or ''}\n{mail.get('body') or ''}"
        times, _declared = zones.written_times(text)
        for entry in times:
            zone = entry.zone
            if not zone.resolved or zone.is_ist:
                continue
            for day in (start.date(), start.date() - timedelta(days=1)):
                converted = zones.convert_to_ist(day, _hhmm(entry.start), zone=zone)
                if converted.ist_date != start.date().isoformat():
                    continue
                verdict = None
                if converted.ist_start == _hhmm(booked_minutes):
                    verdict = "correct"
                elif entry.start == booked_minutes and day == start.date():
                    verdict = "WRONG"
                if verdict:
                    found.append({
                        "id": slot["id"], "name": slot["name"], "booked_ist": f"{slot['date']} {slot['time']}",
                        "verdict": verdict, "written": " ".join(text[entry.span[0]:entry.span[1]].split())[:80],
                        "written_zone": zone.label, "correct_ist": f"{converted.ist_date} {converted.ist_start}",
                        "mail": (mail.get("subject") or "")[:90], "company": slot.get("company") or "",
                    })
    return found


def main(source: str, target: str) -> None:
    data = json.loads(Path(source).read_text(encoding="utf-8"))
    slots, mails = data["slots"], data["mail"]
    by_booking = {str(m["bid"]): m for m in mails if m.get("bid")}
    by_message = {str(m["mid"]): m for m in mails if m.get("mid")}
    ai_rows, form_rows = [], []
    for slot in slots:
        if slot.get("src") == "ai_auto_booked":
            mail = by_booking.get(str(slot["id"])) or by_message.get(str(slot.get("msg") or ""))
            ai_rows.append(audit_ai_booking(slot, mail))
        else:
            form_rows.extend(audit_form_booking(slot, mails))
    # One verdict per form slot: a correct conversion outweighs a coincidence.
    form_best: dict[str, dict] = {}
    for row in form_rows:
        kept = form_best.get(row["id"])
        if kept is None or (kept["verdict"] == "WRONG" and row["verdict"] == "correct"):
            form_best[row["id"]] = row
    ai_counts = Counter(row["verdict"] for row in ai_rows)
    form_counts = Counter(row["verdict"] for row in form_best.values())
    lines = [
        "# Interview time-zone audit (read-only)", "",
        f"Bookings read: {len(slots)} ({sum(1 for s in slots if s.get('src') == 'ai_auto_booked')} automatic from mail, "
        f"{sum(1 for s in slots if s.get('src') != 'ai_auto_booked')} from the Slot Booking form). Mails read: {len(mails)}.", "",
        "## Automatic bookings from mail", "",
        *[f"- {verdict}: {count}" for verdict, count in ai_counts.most_common()], "",
    ]
    attention = [r for r in ai_rows if r["verdict"] in {"WRONG", "suspect"} or r["verdict"].startswith("ambiguous")]
    if attention:
        lines += ["| Booking | Candidate | Booked (IST) | Recorded zone | Mail writes | Should be (IST) | Verdict |",
                  "|---|---|---|---|---|---|---|"]
        lines += [f"| {r['id']} | {r['name']} | {r['booked_ist']} | {r['recorded_zone']} | {r.get('quote') or r.get('detail', '')} "
                  f"| {r.get('correct_ist', '')} | {r['verdict']} |" for r in attention]
        lines.append("")
    bare = [r for r in ai_rows if r["verdict"].startswith("bare_time")]
    if bare:
        lines += ["### Booked as IST from a time written with no zone", "",
                  "Correct only if the sender meant India time. The new rule sends these to a person.", ""]
        lines += [f"- {r['id']} {r['name']} -- {r['booked_ist']} IST -- \"{r.get('quote', '')}\" ({r['mail']})" for r in bare]
        lines.append("")
    lines += ["## Slot Booking form bookings, against the same candidate's mails", "",
              f"Form bookings with a matching non-IST mail time: {len(form_best)}",
              *[f"- {verdict}: {count}" for verdict, count in form_counts.most_common()], ""]
    wrong_form = [r for r in form_best.values() if r["verdict"] == "WRONG"]
    if wrong_form:
        lines += ["| Booking | Candidate | Booked (IST) | Mail writes | Should be (IST) |", "|---|---|---|---|---|"]
        lines += [f"| {r['id']} | {r['name']} | {r['booked_ist']} | {r['written']} | {r['correct_ist']} |" for r in wrong_form]
        lines.append("")
    Path(target).write_text("\n".join(lines), encoding="utf-8")
    Path(target).with_suffix(".json").write_text(
        json.dumps({"ai": ai_rows, "form": list(form_best.values())}, indent=1, ensure_ascii=False), encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
