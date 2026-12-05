"""Проверка очереди (п. 3.2 методички): остановленный обработчик, событие в очереди, повтор события.

    1. Остановите обработчик (Ctrl+C в его окне), сервис оставьте работающим, SUMMARY_MODE=snapshot.
    2. python load/queue_check.py                 # создаёт заявку и показывает очередь
    3. запустите обработчик:  python -m app.worker   (и дождитесь строки «сообщений 1, пересчёт …»)
    4. python load/queue_check.py --after         # повторяет то же событие и проверяет, что учтено один раз

Состояние между шагами хранится в results/queue_check.json.
"""
import argparse
import json
import os
import time
from pathlib import Path

import httpx
import psycopg
import redis

ap = argparse.ArgumentParser()
ap.add_argument("--after", action="store_true")
ap.add_argument("--base", default="http://localhost:8000")
args = ap.parse_args()

S = os.environ.get("DB_SCHEMA", "anzhelika_merdenova")
stream = f"{S}:summary_events"
db = psycopg.connect(os.environ.get("DATABASE_URL", "postgresql+psycopg://app:changeme@localhost:5432/anzhelika_merdenova")
                     .replace("+psycopg", ""), autocommit=True)
r = redis.Redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379/0"), decode_responses=True)
state_file = Path("results/queue_check.json")


def snap():
    return db.execute(f'SELECT version, events_applied, payload FROM "{S}".summary_snapshot WHERE id = 1').fetchone()


def api_summary():
    c = httpx.Client(base_url=args.base, timeout=60)
    c.post("/api/login", json={"login": "agent1", "password": "demo"})
    return c.get("/api/summary").json()


if not args.after:
    version, applied, _ = snap() or (0, 0, None)
    open_before = api_summary()["open_total"]
    c = httpx.Client(base_url=args.base, timeout=60)
    c.post("/api/login", json={"login": "agent1", "password": "demo"})
    t = c.post("/api/tickets", json={"title": "Проверка очереди", "body": "x", "category_id": 1})
    ticket_id = t.json()["id"]
    entries = r.xrange(stream)
    event = entries[-1][1]
    print(f"заявка №{ticket_id} создана, ответ {t.status_code}")
    print(f"очередь {stream}: сообщений {r.xlen(stream)}; последнее: {event}")
    print(f"сводка до обработчика: open_total={api_summary()['open_total']} (было {open_before}), версия {version}, учтено событий {applied}")
    state_file.write_text(json.dumps({"ticket_id": ticket_id, "event": event, "open_before": open_before,
                                      "version": version, "applied": applied}))
    print("теперь запустите обработчик (python -m app.worker), затем: python load/queue_check.py --after")
else:
    st = json.loads(state_file.read_text())
    for _ in range(100):
        if r.xlen(stream) == 0:
            break
        time.sleep(0.1)
    version, applied, _ = snap()
    now_open = api_summary()["open_total"]
    print(f"после обработчика: сообщений в очереди {r.xlen(stream)}, open_total={now_open} (было {st['open_before']}), "
          f"версия {version}, учтено событий {applied}")
    ok1 = now_open == st["open_before"] + 1 and applied == st["applied"] + 1
    print("первая передача учтена один раз:", "да" if ok1 else "НЕТ")
    r.xadd(stream, st["event"])   # то же событие, тот же event_id
    time.sleep(max(2.0, float(os.environ.get("SUMMARY_MIN_INTERVAL_S", "0.5")) + 1.5))
    version2, applied2, _ = snap()
    print(f"после повторной передачи: сообщений в очереди {r.xlen(stream)}, учтено событий {applied2}, версия {version2}")
    print("повтор не создал второй записи:", "да" if applied2 == applied else "НЕТ",
          "(версия могла вырасти из-за пересчёта по таймеру — это не повтор события)" if version2 != version else "")
