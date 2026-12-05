"""Замер одного вызова GET /api/summary: число запросов, время, контрольное значение ответа.

    python load/stage3_probe.py --label orig       # на коммите ДЗ 2 (b8d5d0d): исходная версия
    python load/stage3_probe.py --label sql        # SUMMARY_MODE=live: после правки SQL
    python load/stage3_probe.py --label snapshot   # SUMMARY_MODE=snapshot: готовая сводка (при работающем обработчике)

Сервис запущен на рабочем наполнении (python seed.py --size work). Один прогревочный вызов не считается.
Результат: results/stage3_probe_<label>.json и строка в консоли.
"""
import argparse
import hashlib
import json
import statistics
import time
from pathlib import Path

import httpx

ap = argparse.ArgumentParser()
ap.add_argument("--label", required=True)
ap.add_argument("--base", default="http://localhost:8000")
ap.add_argument("--repeats", type=int, default=5)
args = ap.parse_args()

c = httpx.Client(base_url=args.base, timeout=600)
assert c.post("/api/login", json={"login": "agent1", "password": "demo"}).status_code == 200
c.get("/api/summary")  # прогрев
rows = []
for _ in range(args.repeats):
    t0 = time.perf_counter()
    r = c.get("/api/summary")
    ms = (time.perf_counter() - t0) * 1000
    assert r.status_code == 200, r.text
    body = r.json()
    rows.append({"client_ms": ms, "server_ms": float(r.headers["x-response-time-ms"]),
                 "db_ms": float(r.headers["x-db-time-ms"]), "queries": int(r.headers["x-db-queries"]),
                 "age_ms": float(r.headers.get("x-summary-age-ms", 0))})
key = [(i["category_id"], i["open"], i["violated"]) for i in body["by_category"]]
out = {
    "label": args.label, "repeats": args.repeats,
    "open_total": body["open_total"], "violated_total": body["violated_total"], "categories": len(key),
    "checksum": hashlib.md5(json.dumps(key).encode()).hexdigest()[:8],   # открытые и нарушившие по категориям
    "queries": statistics.median(r["queries"] for r in rows),
    "server_ms": statistics.median(r["server_ms"] for r in rows),
    "db_ms": statistics.median(r["db_ms"] for r in rows),
    "client_ms": statistics.median(r["client_ms"] for r in rows),
    "max_age_ms": max(r["age_ms"] for r in rows),
}
Path("results").mkdir(exist_ok=True)
Path(f"results/stage3_probe_{args.label}.json").write_text(json.dumps(out, ensure_ascii=False, indent=2))
print(json.dumps(out, ensure_ascii=False, indent=2))
