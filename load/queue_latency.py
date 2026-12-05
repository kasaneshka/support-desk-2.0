"""Таблица 4: два интервала для одного и того же действия с заявкой.

    SUMMARY_MODE=live      (до очереди)   — сервис запущен без очереди, сводка считается при каждом запросе
    SUMMARY_MODE=snapshot  (с очередью)   — сервис и обработчик запущены

    python load/queue_latency.py --label live
    python load/queue_latency.py --label snapshot

Действие: сотрудник закрывает заявку «в работе» (PATCH …/status → closed); число открытых заявок в сводке уменьшается на 1.
Интервал 1 — от отправки запроса до ответа сервиса. Интервал 2 — от отправки запроса до ответа GET /api/summary,
в котором уже учтено изменение (опрос подряд, без пауз). Серия из --repeats действий, пауза между ними 2 с.
"""
import argparse
import json
import math
import statistics
import time
from pathlib import Path

import httpx

ap = argparse.ArgumentParser()
ap.add_argument("--label", required=True)
ap.add_argument("--base", default="http://localhost:8000")
ap.add_argument("--repeats", type=int, default=10)
args = ap.parse_args()

c = httpx.Client(base_url=args.base, timeout=600)
assert c.post("/api/login", json={"login": "agent1", "password": "demo"}).status_code == 200
ids = [t["id"] for t in c.get("/api/tickets?status=in_progress&size=100&page=3").json()["items"]][: args.repeats]
assert len(ids) == args.repeats, "мало заявок в работе на странице 3"
open_now = c.get("/api/summary").json()["open_total"]
resp, vis = [], []
for tid in ids:
    time.sleep(2)
    t0 = time.perf_counter()
    r = c.patch(f"/api/tickets/{tid}/status", json={"status": "closed"})
    t1 = time.perf_counter()
    assert r.status_code == 200, r.text
    while True:
        s = c.get("/api/summary").json()["open_total"]
        t2 = time.perf_counter()
        if s == open_now - 1 or t2 - t0 > 60:
            break
    assert s == open_now - 1, "сводка не обновилась за 60 с"
    open_now = s
    resp.append((t1 - t0) * 1000)
    vis.append((t2 - t0) * 1000)


def p95(v):
    v = sorted(v)
    return v[max(0, math.ceil(0.95 * len(v)) - 1)]


out = {"label": args.label, "repeats": args.repeats,
       "to_response_ms": {"p50": statistics.median(resp), "p95": p95(resp), "max": max(resp)},
       "to_summary_ms": {"p50": statistics.median(vis), "p95": p95(vis), "max": max(vis)}}
Path("results").mkdir(exist_ok=True)
Path(f"results/stage3_queue_{args.label}.json").write_text(json.dumps(out, ensure_ascii=False, indent=2))
print(json.dumps(out, ensure_ascii=False, indent=2))
