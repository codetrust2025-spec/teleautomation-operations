"""Daily Ops: no unresolved interview drops out of sight (11 Dec 2026).

Production, 11 Dec: 14 interviews had ended with no attendance or status
recorded (3 on the 8th, 2 on the 9th, 6 on the 10th, 3 on the 11th), and
Daily Ops listed none of them. Its opening view asked for
`upcoming_only` over today..today+30, and `interview_monitor` split the rows
and threw the ended half away: a sitting vanished from the page the hour it
ended, and only reappeared if someone picked its exact date. The 30-day
window also cut off pending sittings further ahead.

The contract now:

* `pending_status` lists every sitting whose time has passed with no status,
  whatever its date, until a status is recorded;
* `upcoming_only` lists every pending sitting still to come, at any distance,
  and its `awaiting_count` is the size of the Pending Status list;
* the summary's `awaiting_status_count` is that same number in every view
  (the Pending Status button), filters included;
* the sidebar's `interview_upcoming(all_time=True)` counts both halves.

Names are invented.
"""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from features import candidate_store as cs


def _row(cid, day, time="10:00 AM", end="11:00 AM", status="", superseded="", name=None, attendee="Staff Two"):
    return {
        "id": cid,
        "name": name or f"{cid} Fakename",
        "date": day,
        "time": time,
        "time_end": end,
        "slot_confirmed": True,
        "interview_attendance_status": status,
        "superseded_by_booking_id": superseded,
        "stage": "in_progress",
        "technology": "Python",
        "interview_round": "L1",
        "interview_attendee": attendee,
    }


TODAY = date.today()


def _iso(days):
    return (TODAY + timedelta(days=days)).isoformat()


ENDED_UNRESOLVED = {"ended_400d", "ended_5d", "ended_1d"}
STILL_TO_COME = {"ahead_2d", "ahead_90d"}


@pytest.fixture()
def roster(monkeypatch):
    rows = [
        _row("ended_400d", _iso(-400), name="Asha Fakename"),
        _row("ended_5d", _iso(-5), attendee="Staff One"),
        _row("ended_1d", _iso(-1)),
        _row("ahead_2d", _iso(2), "03:00 PM", "04:00 PM"),
        # Beyond the 30 days the page asks for.
        _row("ahead_90d", _iso(90)),
        # Resolved or no longer standing: in no unresolved list.
        _row("done_5d", _iso(-5), status="attended"),
        _row("cancelled_1d", _iso(-1), status="cancelled"),
        _row("superseded_1d", _iso(-1), superseded="other_booking"),
        _row("done_ahead", _iso(3), status="attended"),
    ]
    monkeypatch.setattr(cs, "_load", lambda: {"candidates": rows})
    return rows


def ids(payload):
    return {row["id"] for row in payload["interviews"]}


WINDOW = (_iso(0), _iso(30))


def test_pending_status_lists_every_ended_unresolved_sitting_whatever_its_date(roster):
    result = cs.interview_monitor(*WINDOW, pending_status=True)
    assert ids(result) == ENDED_UNRESOLVED
    assert result["count"] == result["awaiting_count"] == 3
    assert result["pending_count"] == 3
    assert (result["from"], result["to"]) == cs._ALL_TIME_SPAN
    assert {row["slot_phase"] for row in result["interviews"]} == {"awaiting_status"}
    # Whatever range is asked for: nobody can be expected to guess the date.
    assert ids(cs.interview_monitor(_iso(500), _iso(501), pending_status=True)) == ENDED_UNRESOLVED


def test_upcoming_lists_every_sitting_still_to_come_and_counts_the_ended_ones(roster):
    result = cs.interview_monitor(*WINDOW, upcoming_only=True)
    assert ids(result) == STILL_TO_COME
    assert result["awaiting_count"] == len(ENDED_UNRESOLVED)
    # The two views never share a row, and between them hold every unresolved one.
    unresolved = cs.interview_monitor(*WINDOW, unresolved_only=True)
    assert ids(unresolved) == ENDED_UNRESOLVED | STILL_TO_COME


def test_a_status_recorded_takes_a_sitting_out_of_pending_status(roster):
    next(row for row in roster if row["id"] == "ended_5d")["interview_attendance_status"] = "attended"
    result = cs.interview_monitor(*WINDOW, pending_status=True)
    assert ids(result) == ENDED_UNRESOLVED - {"ended_5d"}
    assert cs.interview_global_summary(*WINDOW)["awaiting_status_count"] == 2


def test_the_button_count_is_the_pending_status_list_in_every_view(roster):
    listed = cs.interview_monitor(*WINDOW, pending_status=True)["count"]
    for view in ({"upcoming_only": True}, {"pending_status": True}, {}):
        assert cs.interview_global_summary(*WINDOW, **view)["awaiting_status_count"] == listed
    # A Today view reads one day, and the button still counts every date.
    assert cs.interview_global_summary(_iso(0), _iso(0))["awaiting_status_count"] == listed


def test_the_button_count_narrows_with_the_filters_as_the_list_does(roster):
    for filters in ({"filter_attendee": ["Staff One"]}, {"filter_search": "asha"}):
        listed = cs.interview_monitor(*WINDOW, pending_status=True, **filters)
        summary = cs.interview_global_summary(*WINDOW, **filters)
        assert summary["awaiting_status_count"] == listed["count"] == 1


def test_the_pending_status_summary_describes_its_rows(roster):
    summary = cs.interview_global_summary(*WINDOW, pending_status=True)
    assert summary["booking_overview"]["total"] == 3
    assert summary["interviews"]["pending_count"] == 3


def test_the_sidebar_counts_every_unresolved_sitting(roster):
    result = cs.interview_upcoming(days=30, include_today_pending=True, all_time=True)
    assert result["pending_count"] == 5
    assert result["scheduled_count"] == len(STILL_TO_COME)
    assert result["awaiting_status_count"] == len(ENDED_UNRESOLVED)
    # Without it, `days` still bounds the read ahead: the 90-day-ahead sitting
    # is missed (and a 30-day lookback missed the 400-day-old one too).
    assert cs.interview_upcoming(days=30, include_today_pending=True)["pending_count"] == 4
    assert cs.interview_upcoming(days=30, include_today_pending=True, lookback_days=30)["pending_count"] == 3


def test_the_routes_pass_the_new_parameters_through(roster, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.routers import candidates as router_module

    monkeypatch.setattr(router_module, "_viewer_reference", lambda request: None)
    app = FastAPI()
    app.include_router(router_module.router)
    client = TestClient(app)
    span = f"from={WINDOW[0]}&to={WINDOW[1]}"

    monitor = client.get(f"/candidates/interviews/monitor?{span}&pending_status=true").json()
    assert ids(monitor) == ENDED_UNRESOLVED
    upcoming = client.get(f"/candidates/interviews/monitor?{span}&upcoming_only=true").json()
    assert ids(upcoming) == STILL_TO_COME
    assert upcoming["awaiting_count"] == 3
    summary = client.get(f"/candidates/interviews/global?{span}&pending_status=true").json()
    assert (summary["booking_overview"]["total"], summary["awaiting_status_count"]) == (3, 3)
    sidebar = client.get("/candidates/interviews/upcoming?days=30&include_today=true&all_time=true").json()
    assert sidebar["pending_count"] == 5
