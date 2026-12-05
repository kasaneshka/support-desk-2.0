"""Сравнение версий «до» и «после»: таблицы 6–8 отчёта, графики p95 и запас до порога.

    python load/compare.py [--after-tag after]

До: results/steps_mixed.json, steps_heavy.json (второе задание). После: results/steps_mixed_<tag>.json и т. д.
(python load/run_steps.py ... --tag after). Графики — results/compare_mixed.png, compare_heavy.png (нужен matplotlib).
"""
import argparse
import csv
import json
from pathlib import Path

R = Path("results")
ap = argparse.ArgumentParser()
ap.add_argument("--after-tag", default="after")
ap.add_argument("--before-tag", default="", help="тег исходных замеров (например, before2 — повторные замеры старой версии)")
_a = ap.parse_args()
tag, btag = _a.after_tag, _a.before_tag
f = lambda x, n=1: f"{x:.{n}f}".replace(".", ",")


def load(scn, t=""):
    p = R / f"steps_{scn}{'_' + t if t else ''}.json"
    return json.loads(p.read_text()) if p.exists() else None


def cpu_by_step(scn, t=""):
    p = R / f"resources_{scn}{'_' + t if t else ''}.csv"
    out = {}
    if p.exists():
        for row in csv.DictReader(p.open()):
            out.setdefault(row["step"], []).append(row)
    return {k: {"app_avg": sum(float(r["app_cpu_pct"]) for r in v) / len(v), "app_max": max(float(r["app_cpu_pct"]) for r in v),
                "db_avg": sum(float(r["db_cpu_pct"]) for r in v) / len(v),
                "worker_avg": sum(float(r.get("worker_cpu_pct") or 0) for r in v) / len(v)} for k, v in out.items()}


def table(title, ver, d):
    print(f"\n{title}\nВерсия | Задано | Факт | p50 | p95 | Макс. | Ошибки, % | Пропуски")
    for s in d["steps"]:
        print(f"{ver} | {format(s['rate'], 'g').replace('.', ',')} | {f(s['actual_rate'], 2)} | {f(s['p50_ms'])} | {f(s['p95_ms'])} | {f(s['max_ms'])} | "
              f"{f(s['fail_rate'] * 100, 2)} | {s['dropped']:.0f}")


def boundary(d):
    steps = d["steps"]
    bad = [s for s in steps if not s["passed"]]
    first_bad = bad[0]["rate"] if bad else None
    ok = [s["rate"] for s in steps if s["passed"] and (first_bad is None or s["rate"] < first_bad)]
    return (max(ok) if ok else None), first_bad


def plot(scn, before, after, name):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("matplotlib не установлен — график не построен (pip install matplotlib)")
        return
    fig, ax = plt.subplots(figsize=(7.5, 4.2), dpi=150)
    for d, label, style in ((before, "до оптимизации", "o-"), (after, "после оптимизации", "s-")):
        if d:
            ax.plot([s["rate"] for s in d["steps"]], [s["p95_ms"] for s in d["steps"]], style, label=f"p95, {label}")
    ax.axhline(500, color="#c0392b", ls="--", label="порог p95 = 500 мс")
    ax.set_xscale("log"); ax.set_yscale("log")
    ax.set_xlabel("Частота, запросов в секунду"); ax.set_ylabel("p95, мс"); ax.grid(alpha=.3, which="both"); ax.legend()
    ax.set_title(name)
    fig.tight_layout(); fig.savefig(R / f"compare_{scn}.png")
    print(f"график: results/compare_{scn}.png")


for scn, title in (("mixed", "Таблица 6 – Смешанный профиль"), ("heavy", "Таблица 7 – Тяжёлая операция (сводка)")):
    b, a = load(scn, btag), load(scn, tag)
    if not b:
        continue
    table(title, "До", b)
    if a:
        table(title, "После", a)
        plot(scn, b, a, "Смешанный профиль" if scn == "mixed" else "Сводка")
    else:
        print(f"(нет results/steps_{scn}_{tag}.json — запустите испытание «после»)")
    if scn == "mixed" and a:
        common = sorted({s["rate"] for s in b["steps"]} & {s["rate"] for s in a["steps"]})[-1]
        pb = next(s["p95_ms"] for s in b["steps"] if s["rate"] == common)
        pa = next(s["p95_ms"] for s in a["steps"] if s["rate"] == common)
        print(f"\nПоследняя общая ступень смешанной нагрузки: {common:g} запросов/с")
        print(f"Запас до порога: до оптимизации {f(500 - pb)} мс, после оптимизации {f(500 - pa)} мс")

print("\nТаблица 8 – Граница нагрузки и ресурс (процессор процесса приложения, % одного ядра, среднее за ступень)")
for scn, nm in (("mixed", "Смешанный"), ("heavy", "Тяжёлая операция")):
    for t, ver in ((btag, "до"), (tag, "после")):
        d = load(scn, t)
        if not d:
            continue
        ok, bad = boundary(d)
        cpu = cpu_by_step(scn, t)
        key = f"{bad:g}" if bad is not None else f"{d['steps'][-1]['rate']:g}"
        c = cpu.get(key) or cpu.get(f"{ok:g}" if ok is not None else "", {})
        res = (f"ступень {key}: приложение {f(c['app_avg'])} % (макс. {f(c['app_max'])}), база {f(c['db_avg'])} %, "
               f"обработчик {f(c['worker_avg'])} %") if c else "нет ряда ресурсов"
        print(f"{nm}, {ver} | последняя выдержанная: {ok if ok is None else format(ok, 'g')} | "
              f"первая за порогом: {'—' if bad is None else format(bad, 'g')} | {res}")
