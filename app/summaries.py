"""Сводка: один агрегирующий SQL, готовый снимок и его пересчёт.

compute_summary — вся логика сводки в одном запросе (вместо запроса комментариев и автора на каждую заявку).
get_summary     — режим live: считает сразу; режим snapshot: читает строку из summary_snapshot.
refresh_snapshot — пересчёт снимка; вызывается фоновым обработчиком (app/worker.py).
"""
import json
from datetime import datetime, timezone

from sqlalchemy import text

from . import rules
from .config import settings


def _t(name: str) -> str:
    return f'"{settings.db_schema}".{name}'


def compute_summary(db, now: datetime) -> dict:
    """Открытые заявки и нарушившие норматив по категориям — одним запросом.

    Первый ответ сотрудника — минимум created_at среди комментариев с ролью agent (как rules.first_agent_reply);
    если ответа нет, срок идёт до now (как rules.reaction_minutes). Категории без открытых заявок остаются в сводке.
    """
    open_list = ", ".join(f"'{s}'" for s in rules.OPEN_STATUSES)
    sql = f"""
        WITH first_reply AS (
            SELECT c.ticket_id, min(c.created_at) AS at
            FROM {_t('comments')} c JOIN {_t('users')} u ON u.id = c.author_id
            WHERE u.role = 'agent' GROUP BY c.ticket_id)
        SELECT cat.id, cat.name, cat.reaction_norm_minutes,
               count(t.id) AS open,
               count(t.id) FILTER (WHERE coalesce(fr.at, CAST(:now AS timestamptz)) - t.created_at
                                         > make_interval(mins => cat.reaction_norm_minutes)) AS violated
        FROM {_t('categories')} cat
        LEFT JOIN {_t('tickets')} t ON t.category_id = cat.id AND t.status IN ({open_list})
        LEFT JOIN first_reply fr ON fr.ticket_id = t.id
        GROUP BY cat.id, cat.name, cat.reaction_norm_minutes ORDER BY cat.id"""
    items = []
    for cid, name, norm, open_n, violated in db.execute(text(sql), {"now": now}).all():
        items.append({
            "category_id": cid, "name": name, "reaction_norm_minutes": norm,
            "open": open_n, "violated": violated,
            "violated_share": round(violated / open_n, 4) if open_n else 0.0,
        })
    open_total = sum(i["open"] for i in items)
    violated_total = sum(i["violated"] for i in items)
    return {
        "open_total": open_total,
        "violated_total": violated_total,
        "violated_share": round(violated_total / open_total, 4) if open_total else 0.0,
        "by_category": items,
    }


def read_snapshot(db):
    """(payload, computed_at, version, events_applied) или None, если снимка ещё нет."""
    row = db.execute(text(f"SELECT payload, computed_at, version, events_applied FROM {_t('summary_snapshot')} "
                          "WHERE id = 1")).first()
    return None if row is None else tuple(row)


def refresh_snapshot(db, event_ids=(), force: bool = False):
    """Учитывает события и пересчитывает снимок.

    Повторные event_id игнорируются (первичный ключ summary_events): если новых событий нет и пересчёт
    не форсирован, снимок не трогается и возвращается None. Иначе — {"new", "version", "ms"}.
    Учёт событий и запись снимка — в одной транзакции.
    """
    t0 = datetime.now(timezone.utc)
    ids = sorted(set(event_ids))
    new = 0
    if ids:
        values = ", ".join(f"(:e{i})" for i in range(len(ids)))
        params = {f"e{i}": e for i, e in enumerate(ids)}
        new = len(db.execute(text(f"INSERT INTO {_t('summary_events')} (event_id) VALUES {values} "
                                  "ON CONFLICT (event_id) DO NOTHING RETURNING event_id"), params).all())
    if new == 0 and not force:
        db.rollback()
        return None
    now = datetime.now(timezone.utc)
    payload = compute_summary(db, now)
    version = db.execute(text(f"""
        INSERT INTO {_t('summary_snapshot')} (id, payload, version, events_applied, computed_at)
        VALUES (1, CAST(:payload AS jsonb), 1, :new, :now)
        ON CONFLICT (id) DO UPDATE SET payload = EXCLUDED.payload,
            version = {_t('summary_snapshot')}.version + 1,
            events_applied = {_t('summary_snapshot')}.events_applied + EXCLUDED.events_applied,
            computed_at = EXCLUDED.computed_at
        RETURNING version"""), {"payload": json.dumps(payload), "new": new, "now": now}).scalar_one()
    db.commit()
    return {"new": new, "version": version, "ms": (datetime.now(timezone.utc) - t0).total_seconds() * 1000}


def get_summary(db):
    """(сводка, возраст в мс). Если снимка нет (первый вызов после наполнения) — считает и сохраняет его."""
    if settings.summary_mode == "live":
        return compute_summary(db, datetime.now(timezone.utc)), 0.0
    snap = read_snapshot(db)
    if snap is None:
        refresh_snapshot(db, force=True)
        snap = read_snapshot(db)
    payload, computed_at = snap[0], snap[1]
    return payload, (datetime.now(timezone.utc) - computed_at).total_seconds() * 1000
