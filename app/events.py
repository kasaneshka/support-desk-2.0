"""Очередь сообщений: события «данные заявок изменились» для фонового пересчёта сводки.

Брокер — Redis Streams (поток + группа потребителей: сообщение остаётся в потоке, пока обработчик его не
подтвердит, поэтому остановленный обработчик ничего не теряет). Для тестов есть MemoryQueue с тем же интерфейсом.
Сбой брокера не ломает запрос: изменение уже записано в PostgreSQL, а обработчик пересчитывает сводку и по таймеру.
"""
import logging
import threading
import time
import uuid
from dataclasses import dataclass

from .config import settings

log = logging.getLogger("support.events")


@dataclass
class Message:
    id: str                 # идентификатор в брокере — нужен для подтверждения
    event_id: str           # идентификатор события — по нему отбрасываются повторы
    kind: str
    ticket_id: str


class RedisQueue:
    group = "summary-workers"
    consumer = "worker-1"

    def __init__(self, url=None, stream=None, socket_timeout=0.5):
        import redis
        self.r = redis.Redis.from_url(url or settings.redis_url, decode_responses=True, protocol=2,
                                      socket_connect_timeout=0.5, socket_timeout=socket_timeout)
        self.stream = stream or settings.queue_name

    def publish(self, kind, ticket_id="", event_id=None) -> str:
        event_id = event_id or uuid.uuid4().hex
        self.r.xadd(self.stream, {"event_id": event_id, "kind": kind, "ticket_id": str(ticket_id)},
                    maxlen=100_000, approximate=True)
        return event_id

    def ensure_group(self):
        import redis
        try:  # id="0": события, опубликованные до первого запуска обработчика, тоже будут обработаны
            self.r.xgroup_create(self.stream, self.group, id="0", mkstream=True)
        except redis.exceptions.ResponseError as e:
            if "BUSYGROUP" not in str(e):
                raise

    def read(self, count=200, block_ms=1000, pending=False):
        """pending=True — сообщения, выданные обработчику, но не подтверждённые (после сбоя)."""
        if pending:
            resp = self.r.xreadgroup(self.group, self.consumer, {self.stream: "0"}, count=count)
        else:
            resp = self.r.xreadgroup(self.group, self.consumer, {self.stream: ">"}, count=count,
                                     block=max(1, int(block_ms)))
        out = []
        for _stream, entries in resp or []:
            for mid, f in entries:
                out.append(Message(mid, f.get("event_id", mid), f.get("kind", ""), f.get("ticket_id", "")))
        return out

    def ack(self, messages):
        ids = [m.id for m in messages]
        if ids:
            self.r.xack(self.stream, self.group, *ids)
            self.r.xdel(self.stream, *ids)   # в потоке остаются только необработанные сообщения

    def size(self) -> int:
        return self.r.xlen(self.stream)

    def purge(self):
        self.r.delete(self.stream)


class MemoryQueue:
    """Очередь в памяти для тестов: тот же интерфейс, что у RedisQueue."""

    def __init__(self):
        self.items, self.delivered, self.lock, self.n = [], [], threading.Lock(), 0

    def publish(self, kind, ticket_id="", event_id=None) -> str:
        event_id = event_id or uuid.uuid4().hex
        with self.lock:
            self.n += 1
            self.items.append(Message(f"{self.n}-0", event_id, kind, str(ticket_id)))
        return event_id

    def ensure_group(self):
        pass

    def read(self, count=200, block_ms=0, pending=False):
        with self.lock:
            if pending:
                return list(self.delivered[:count])
            batch, self.items = self.items[:count], self.items[count:]
            self.delivered += batch
            return batch

    def ack(self, messages):
        done = {m.id for m in messages}
        with self.lock:
            self.delivered = [m for m in self.delivered if m.id not in done]

    def size(self) -> int:
        return len(self.items) + len(self.delivered)

    def purge(self):
        with self.lock:
            self.items, self.delivered = [], []


_queue = None
_down_until = 0.0


def get_queue():
    global _queue
    if _queue is None:
        _queue = RedisQueue()
    return _queue


def set_queue(q):
    global _queue, _down_until
    _queue, _down_until = q, 0.0


def publish_change(kind, ticket_id):
    """Вызывается после фиксации изменения. В режиме live очередь не используется."""
    global _down_until
    if settings.summary_mode != "snapshot" or time.monotonic() < _down_until:
        return
    try:
        get_queue().publish(kind, ticket_id)
    except Exception as e:  # noqa: BLE001 — запрос пользователя не должен падать из-за брокера
        _down_until = time.monotonic() + 5
        log.warning("очередь недоступна, событие не отправлено: %s", e)
