"""Фоновый обработчик очереди: python -m app.worker

Читает события из очереди и пересчитывает сводку (app/summaries.py). Пачка событий даёт один пересчёт;
не чаще раза в SUMMARY_MIN_INTERVAL_S и не реже раза в SUMMARY_MAX_AGE_S (срок реакции зависит от текущего времени,
поэтому сводка устаревает и без событий). Ключ --purge очищает очередь и выходит.
"""
import argparse
import time

from .config import settings
from .db import SessionLocal
from . import summaries
from .events import RedisQueue

BATCH = 200


def handle(queue, messages, force=False):
    """Учесть пачку сообщений, затем подтвердить её. При сбое подтверждения нет — сообщения придут снова."""
    with SessionLocal() as db:
        result = summaries.refresh_snapshot(db, [m.event_id for m in messages], force=force)
    queue.ack(messages)
    return result


def run(queue, stop=None, log=print):
    queue.ensure_group()
    while True:  # сообщения, выданные до сбоя и не подтверждённые
        pend = queue.read(BATCH, pending=True)
        if not pend:
            break
        log(f"невыполненных сообщений с прошлого запуска: {len(pend)}")
        handle(queue, pend)
    log(f"обработчик запущен, очередь {settings.queue_name}, первый пересчёт: {handle(queue, [], force=True)}")
    last = time.monotonic()
    while not (stop and stop.is_set()):
        try:
            wait = max(0.0, settings.summary_max_age_s - (time.monotonic() - last))
            msgs = queue.read(BATCH, block_ms=max(1, wait * 1000))
            stale = time.monotonic() - last >= settings.summary_max_age_s
            if msgs or stale:
                res = handle(queue, msgs, force=stale)
                last = time.monotonic()
                log(f"сообщений {len(msgs)}, пересчёт: {res if res else 'не нужен (повторы)'}")
                time.sleep(settings.summary_min_interval_s)
        except KeyboardInterrupt:
            raise
        except Exception as e:  # noqa: BLE001 — например, база пересоздаётся; сообщения не подтверждены и придут снова
            log(f"ошибка обработки: {e}")
            time.sleep(1)
            try:  # очередь могли удалить (seed.py очищает её) — вместе с очередью исчезает и группа потребителей
                queue.ensure_group()
            except Exception:  # noqa: BLE001
                pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--purge", action="store_true", help="очистить очередь и выйти")
    args = ap.parse_args()
    queue = RedisQueue(socket_timeout=10)
    if args.purge:
        queue.purge()
        print("очередь очищена")
        return
    try:
        run(queue)
    except KeyboardInterrupt:
        print("остановлен")


if __name__ == "__main__":
    main()
