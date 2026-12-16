"""Tests for Telegram Bot API client, dispatcher security/commands, and webhook verification."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.analytics.query_plan import FinancialQueryPlan, QueryFilters
from app.config import Settings
from app.database.base import Base
from app.main import create_app
from app.models import Tenant
from app.telegram.client import TelegramBotClient, split_telegram_message
from app.telegram.service import process_telegram_update, reset_telegram_runtime_state


def _sqlite_session_factory() -> sessionmaker[Session]:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _enable_fk(dbapi_conn: Any, _: Any) -> None:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)


class _StubAIClient:
    def __init__(self) -> None:
        self.seen_histories: list[Any] = []

    def plan_financial_question(
        self,
        question: str,
        *,
        history: list[dict[str, str]] | None = None,
        as_of_date: date | None = None,
    ) -> FinancialQueryPlan:
        self.seen_histories.append(list(history or []))
        return FinancialQueryPlan(
            intent="metric_query",
            metric_id="net_sales",
            filters=QueryFilters(),
        )

    def explain_financial_result(self, question: str, *, plan: FinancialQueryPlan, result: Any) -> str:
        return ""


def test_split_message_and_telegram_client_markdown_fallback() -> None:
    chunks = split_telegram_message(("Line one\n" * 600).strip(), max_len=100)
    assert len(chunks) > 10 and all(len(c) <= 100 for c in chunks)

    calls: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        body = json.loads(request.content.decode())
        calls.append(body)
        if body.get("parse_mode") == "Markdown":
            return httpx.Response(400, json={"ok": False, "description": "Bad Request: can't parse entities"})
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})

    client = TelegramBotClient(
        Settings(_env_file=None, telegram_bot_token="bot-token-test"),
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    res = client.send_message(12345, "Test _unclosed markdown")
    assert len(res) == 1
    assert len(calls) == 2
    assert calls[1].get("parse_mode") is None


def test_telegram_dispatcher_auth_commands_dedup_and_followup_context() -> None:
    reset_telegram_runtime_state()
    factory = _sqlite_session_factory()
    tenant_id = uuid.uuid4()
    with factory() as sess:
        sess.add(Tenant(id=tenant_id, code="namma", name="Namma Oota"))
        sess.commit()

    sent: list[tuple[int, str]] = []

    class _RecorderClient(TelegramBotClient):
        def send_message(self, chat_id: int, text: str) -> list[dict[str, Any]]:
            sent.append((chat_id, text))
            return [{"ok": True}]

    settings = Settings(
        _env_file=None,
        telegram_bot_token="bot-token-test",
        telegram_allowed_user_ids=[999001],
        telegram_demo_tenant_id=tenant_id,
    )
    tg_client = _RecorderClient(settings)
    ai = _StubAIClient()

    # 1. Group chat rejected
    res_grp = process_telegram_update(
        {"update_id": 1, "message": {"chat": {"id": -1001, "type": "group"}, "from": {"id": 999001}, "text": "/status"}},
        settings=settings,
        session_factory=factory,
        telegram_client=tg_client,
        ai_client=ai,
    )
    assert res_grp.status == "denied_non_private"

    # 2. Unauthorized user gets numeric ID only
    res_unauth = process_telegram_update(
        {"update_id": 2, "message": {"chat": {"id": 777, "type": "private"}, "from": {"id": 888}, "text": "Show sales"}},
        settings=settings,
        session_factory=factory,
        telegram_client=tg_client,
        ai_client=ai,
    )
    assert res_unauth.status == "unauthorized"
    assert "888" in (res_unauth.reply_text or "")

    # 3. Authorized /start & /status
    res_start = process_telegram_update(
        {"update_id": 3, "message": {"chat": {"id": 999001, "type": "private"}, "from": {"id": 999001}, "text": "/start"}},
        settings=settings,
        session_factory=factory,
        telegram_client=tg_client,
        ai_client=ai,
    )
    assert res_start.status == "processed" and "Oota CFO" in (res_start.reply_text or "")

    # 4. Duplicate update_id ignored idempotently
    res_dup = process_telegram_update(
        {"update_id": 3, "message": {"chat": {"id": 999001, "type": "private"}, "from": {"id": 999001}, "text": "/start"}},
        settings=settings,
        session_factory=factory,
        telegram_client=tg_client,
        ai_client=ai,
    )
    assert res_dup.status == "duplicate_ignored"

    # 5. Status shows row counts cleanly
    res_status = process_telegram_update(
        {"update_id": 4, "message": {"chat": {"id": 999001, "type": "private"}, "from": {"id": 999001}, "text": "/status"}},
        settings=settings,
        session_factory=factory,
        telegram_client=tg_client,
        ai_client=ai,
    )
    assert "Daily sales: 0 row(s)" in (res_status.reply_text or "")

    # 6. Follow-up question preserves chat history context
    process_telegram_update(
        {"update_id": 5, "message": {"chat": {"id": 999001, "type": "private"}, "from": {"id": 999001}, "text": "Show sales"}},
        settings=settings,
        session_factory=factory,
        telegram_client=tg_client,
        ai_client=ai,
    )
    process_telegram_update(
        {"update_id": 6, "message": {"chat": {"id": 999001, "type": "private"}, "from": {"id": 999001}, "text": "What about Zomato?"}},
        settings=settings,
        session_factory=factory,
        telegram_client=tg_client,
        ai_client=ai,
    )
    assert len(ai.seen_histories[1]) == 2


def test_telegram_webhook_secret_validation() -> None:
    reset_telegram_runtime_state()
    factory = _sqlite_session_factory()
    tenant_id = uuid.uuid4()
    with factory() as sess:
        sess.add(Tenant(id=tenant_id, code="namma", name="Namma Oota"))
        sess.commit()

    settings = Settings(
        _env_file=None,
        app_env="test",
        telegram_bot_token="bot-token-test",
        telegram_webhook_secret="whsec-123456",
        telegram_allowed_user_ids=[555],
        telegram_demo_tenant_id=tenant_id,
    )
    app = create_app(settings)
    app.state.db_session_factory = factory
    app.state.ai_client = _StubAIClient()

    class _NoopClient(TelegramBotClient):
        def send_message(self, chat_id: int, text: str) -> list[dict[str, Any]]:
            return [{"ok": True}]

    app.state.telegram_client = _NoopClient(settings)

    with TestClient(app) as client:
        assert client.post("/api/v1/telegram/webhook", json={"update_id": 10}).status_code == 401
        assert (
            client.post(
                "/api/v1/telegram/webhook",
                headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"},
                json={"update_id": 10},
            ).status_code
            == 401
        )
        ok_resp = client.post(
            "/api/v1/telegram/webhook",
            headers={"X-Telegram-Bot-Api-Secret-Token": "whsec-123456"},
            json={
                "update_id": 11,
                "message": {"chat": {"id": 555, "type": "private"}, "from": {"id": 555}, "text": "/help"},
            },
        )
        assert ok_resp.status_code == 200
        assert ok_resp.json() == {"ok": True, "status": "processed", "intent": "help"}
