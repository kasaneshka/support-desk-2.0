from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .config import settings
from .db import Base

S = settings.db_schema


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    login: Mapped[str] = mapped_column(String(50), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    role: Mapped[str] = mapped_column(String(20))  # customer | agent
    password_hash: Mapped[str] = mapped_column(String(200))


class Category(Base):
    __tablename__ = "categories"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    reaction_norm_minutes: Mapped[int] = mapped_column(Integer)


class Ticket(Base):
    __tablename__ = "tickets"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20))  # new | in_progress | closed
    category_id: Mapped[int] = mapped_column(ForeignKey(f"{S}.categories.id"), index=True)
    author_id: Mapped[int] = mapped_column(ForeignKey(f"{S}.users.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    category: Mapped[Category] = relationship()
    author: Mapped[User] = relationship()
    comments: Mapped[list["Comment"]] = relationship(
        order_by="(Comment.created_at, Comment.id)", back_populates="ticket"
    )


class Comment(Base):
    __tablename__ = "comments"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey(f"{S}.tickets.id"), index=True)
    author_id: Mapped[int] = mapped_column(ForeignKey(f"{S}.users.id"), index=True)
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    ticket: Mapped[Ticket] = relationship(back_populates="comments")
    author: Mapped[User] = relationship()


class SummarySnapshot(Base):
    """Готовая сводка (одна строка id=1): её читает GET /api/summary в режиме snapshot."""
    __tablename__ = "summary_snapshot"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    payload: Mapped[dict] = mapped_column(JSONB)
    version: Mapped[int] = mapped_column(Integer, default=0)          # сколько раз пересчитана
    events_applied: Mapped[int] = mapped_column(Integer, default=0)   # сколько разных событий учтено
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class SummaryEvent(Base):
    """Учтённые события: по event_id обработчик отбрасывает повторы (запись в одной транзакции со сводкой)."""
    __tablename__ = "summary_events"
    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    applied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
