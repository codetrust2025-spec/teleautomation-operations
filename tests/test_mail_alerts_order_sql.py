"""The Mail Alerts list query orders by Mail received, not Tool detected."""
from __future__ import annotations

from core import recruitment_mail_store as store


class Cursor:
    def __init__(self):
        self.executed = []
        self.description = [type("D", (), {"name": "id"})]

    def execute(self, sql, params=None):
        self.executed.append(" ".join(sql.split()))

    def fetchone(self):
        return (0,)

    def fetchall(self):
        return []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class Conn:
    def __init__(self, cursor):
        self.value = cursor

    def cursor(self):
        return self.value

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def test_the_flat_list_orders_by_received_time_newest_first(monkeypatch):
    cursor = Cursor()
    monkeypatch.setattr(store, "get_connection", lambda: Conn(cursor))
    store.list_notifications(filters={"sort": "newest"})
    assert "ORDER BY COALESCE(email_received_at, created_at) DESC, id DESC LIMIT" in cursor.executed[-1]
    assert "ORDER BY created_at" not in cursor.executed[-1]


def test_the_order_helper():
    assert store.notification_order_sql("DESC", "n") == "COALESCE(n.email_received_at, n.created_at) DESC, n.id DESC"
    assert store.notification_order_sql("ASC") == "COALESCE(email_received_at, created_at) ASC, id ASC"
    assert store.notification_order_sql("anything") == "COALESCE(email_received_at, created_at) DESC, id DESC"



def test_tab_counts_use_one_query_and_do_not_inherit_the_selected_tab(monkeypatch):
    cursor = Cursor()
    cursor.fetchone = lambda: (1, 2, 3, 4)
    monkeypatch.setattr(store, "get_connection", lambda: Conn(cursor))
    filters = {"search": "example", "is_read": True, "priority": "retry_pending"}
    assert store.notification_tab_counts(filters) == {"unread": 1, "retry": 2, "booking": 3, "all": 4}
    sql, = cursor.executed
    assert sql.count("count(*) FILTER (WHERE") == 4
    assert sql.count("is_read=%s") == 1
    assert sql.count("ILIKE %s") == 4


def test_successful_booking_tabs_keep_existing_reconciliation(monkeypatch):
    asked = []
    monkeypatch.setattr(store, "list_notifications",
                        lambda **kwargs: ([], asked.append(kwargs) or 1))
    counts = store.notification_tab_counts({"booking_result": "booked", "is_read": True})
    assert counts == {"unread": 1, "retry": 1, "booking": 1, "all": 1}
    assert asked[0]["filters"]["is_read"] is False
    assert "is_read" not in asked[-1]["filters"]
    assert all(call["filters"]["booking_result"] == "booked" for call in asked)
