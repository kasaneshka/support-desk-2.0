"""Сводка в третьем задании: SQL совпадает с правилами, снимок, очередь, повторы, сбой брокера."""
from datetime import datetime, timedelta, timezone

import pytest

from app import events, rules, summaries, worker
from app.config import settings
from app.db import SessionLocal
from app.models import Category, Ticket


def reference(db, now):
    """Прежний алгоритм (цикл по заявкам и комментариям) — эталон для SQL."""
    from sqlalchemy import select
    cats = db.scalars(select(Category).order_by(Category.id)).all()
    rows = {c.id: [0, 0] for c in cats}
    for t in db.scalars(select(Ticket).where(Ticket.status.in_(rules.OPEN_STATUSES))).all():
        fr = rules.first_agent_reply([(c.created_at, c.author.role) for c in t.comments])
        rows[t.category_id][0] += 1
        rows[t.category_id][1] += rules.is_norm_violated(t.created_at, fr, t.category.reaction_norm_minutes, now)
    return [(c.id, rows[c.id][0], rows[c.id][1]) for c in cats]


def test_sql_matches_python_rules(data):
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        got = summaries.compute_summary(db, now)
        assert [(i["category_id"], i["open"], i["violated"]) for i in got["by_category"]] == reference(db, now)


def test_category_without_open_tickets_stays_in_summary(data):
    with SessionLocal() as db:
        db.add(Category(name="Пустая", reaction_norm_minutes=10))
        db.commit()
        got = summaries.compute_summary(db, datetime.now(timezone.utc))
    empty = [c for c in got["by_category"] if c["name"] == "Пустая"][0]
    assert empty["open"] == 0 and empty["violated"] == 0 and empty["violated_share"] == 0.0


def test_snapshot_mode_returns_same_body_as_live(agent_client, monkeypatch, queue):
    live = agent_client.get("/api/summary").json()
    monkeypatch.setattr(settings, "summary_mode", "snapshot")
    snap = agent_client.get("/api/summary")           # снимка ещё нет: считается и сохраняется
    assert snap.status_code == 200 and snap.json() == live
    assert "x-summary-age-ms" in snap.headers
    assert agent_client.get("/api/summary").json() == live


def test_change_goes_to_queue_and_summary_updates_after_worker(agent_client, alice_client, data, monkeypatch, queue):
    monkeypatch.setattr(settings, "summary_mode", "snapshot")
    assert agent_client.get("/api/summary").json()["open_total"] == 3
    r = alice_client.post("/api/tickets", json={"title": "новая", "body": "x", "category_id": 1})
    assert r.status_code == 201                        # ответ подтверждает запись заявки, не обновление сводки
    assert queue.size() == 1
    assert agent_client.get("/api/summary").json()["open_total"] == 3   # снимок ещё прежний
    worker.handle(queue, queue.read(10))
    assert queue.size() == 0
    assert agent_client.get("/api/summary").json()["open_total"] == 4


def test_closing_ticket_updates_summary(agent_client, data, monkeypatch, queue):
    monkeypatch.setattr(settings, "summary_mode", "snapshot")
    agent_client.get("/api/summary")
    tid = data["work_ok"]
    assert agent_client.patch(f"/api/tickets/{tid}/status", json={"status": "closed"}).status_code == 200
    worker.handle(queue, queue.read(10))
    assert agent_client.get("/api/summary").json()["open_total"] == 2


def test_repeated_event_is_applied_once(agent_client, data, monkeypatch, queue):
    monkeypatch.setattr(settings, "summary_mode", "snapshot")
    agent_client.get("/api/summary")
    with SessionLocal() as db:
        before = summaries.read_snapshot(db)
    queue.publish("ticket_created", 1, event_id="same-event")
    queue.publish("ticket_created", 1, event_id="same-event")
    worker.handle(queue, queue.read(10))
    with SessionLocal() as db:
        after_first = summaries.read_snapshot(db)
    assert after_first[3] == before[3] + 1 and after_first[2] == before[2] + 1   # учтено одно событие
    queue.publish("ticket_created", 1, event_id="same-event")                    # повторная передача
    assert worker.handle(queue, queue.read(10)) is None                          # пересчёт не нужен
    with SessionLocal() as db:
        assert summaries.read_snapshot(db)[2:] == after_first[2:]
    assert queue.size() == 0


def test_unacknowledged_messages_are_redelivered(data, queue):
    queue.publish("comment_added", 1)
    assert len(queue.read(10)) == 1
    assert queue.read(10) == []
    pending = queue.read(10, pending=True)             # обработчик упал до подтверждения
    assert len(pending) == 1
    worker.handle(queue, pending)
    assert queue.size() == 0


def test_broker_failure_does_not_break_request(alice_client, monkeypatch):
    class Broken:
        def publish(self, *a, **k):
            raise ConnectionError("брокер недоступен")

    monkeypatch.setattr(settings, "summary_mode", "snapshot")
    events.set_queue(Broken())
    try:
        r = alice_client.post("/api/tickets", json={"title": "t", "body": "x", "category_id": 1})
    finally:
        events.set_queue(None)
    assert r.status_code == 201


def test_live_mode_does_not_use_queue(alice_client, queue):
    alice_client.post("/api/tickets", json={"title": "t", "body": "x", "category_id": 1})
    assert queue.size() == 0
