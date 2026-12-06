import json
import os
import re
import smtplib
from datetime import date, datetime
from email.message import EmailMessage
from typing import Any, Optional

import psycopg2
from psycopg2.extras import RealDictCursor
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

try:
    from gigachat import GigaChat
    from gigachat.models import Chat, Messages, MessagesRole
except ImportError:  # Allows health/database routes to start while dependencies are being installed.
    GigaChat = None
    Chat = Messages = MessagesRole = None

APP_NAME = "Photographer AI Assistant"

GIGACHAT_AUTH_KEY = os.getenv("GIGACHAT_AUTH_KEY", "")
GIGACHAT_SCOPE = os.getenv("GIGACHAT_SCOPE", "GIGACHAT_API_PERS")
GIGACHAT_MODEL = os.getenv("GIGACHAT_MODEL", "GigaChat-3-Ultra")
GIGACHAT_VERIFY_SSL = os.getenv("GIGACHAT_VERIFY_SSL", "false").lower() == "true"

POSTGRES_HOST = os.getenv("POSTGRES_HOST", "postgres")
POSTGRES_PORT = int(os.getenv("POSTGRES_PORT", "5432"))
POSTGRES_DB = os.getenv("POSTGRES_DB", "photographer")
POSTGRES_USER = os.getenv("POSTGRES_USER", "photographer")
POSTGRES_PASSWORD = os.getenv("POSTGRES_PASSWORD", "")

SMTP_HOST = os.getenv("SMTP_HOST", "")
SMTP_PORT = int(os.getenv("SMTP_PORT", "465"))
SMTP_USER = os.getenv("SMTP_USER", "")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
NOTIFY_EMAIL = os.getenv("NOTIFY_EMAIL", "")
SMTP_USE_SSL = os.getenv("SMTP_USE_SSL", "true").lower() == "true"

app = FastAPI(title=APP_NAME, version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("CORS_ORIGINS", "*").split(","),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

SYSTEM_PROMPT = """
Ты виртуальный помощник фотографа.
Твоя задача: вежливо консультировать потенциальных клиентов и последовательно собирать заявку на фотосъёмку.

Информация о фотографе:
- Фотограф работает в городе; выезд в другие места возможен по предварительной договорённости.
- Стиль съёмки: естественные, живые и выразительные фотографии.
- В обработку входят цветокоррекция и ретушь.
- Виды съёмки: портретная, детская, индивидуальная фотопрогулка, уличная,
  для портфолио, Love Story, семейная и для будущих мам.
- Возможные места: студия, улица, парк, кафе, ресторан, магазин или офис.
- Фотограф не подбирает студию за клиента.
- Возможна помощь со стилизацией образа.
- Фотокниги не предлагаются.
- Количество участников: 1, 2–3, 4–6 или 7–10 человек.
- Рабочее время: ежедневно с 09:30 до 20:30. Срочная съёмка возможна по согласованию.
- Минимальная стоимость съёмки: 3000 рублей.
- Для бронирования требуется предоплата. Не называй сумму предоплаты, если её не сообщили.

Порядок работы:
1. Выясни тип съёмки.
2. Уточни желаемую дату и время.
3. Уточни место съёмки и количество участников, если это важно.
4. Спроси пожелания клиента.
5. Собери имя и номер телефона.
6. Кратко перечисли все данные заявки и попроси подтвердить их.
7. Не утверждай, что заявка отправлена, пока backend не подтвердил её сохранение.

Правила:
- Задавай по одному-два коротких вопроса, не перегружай клиента.
- Не придумывай свободные даты, цены и условия.
- Если данных не хватает, продолжай уточнять.
- Если клиент просит связаться с фотографом, предложи оставить имя и телефон.
- Отвечай на русском языке, доброжелательно и естественно.
"""

def get_giga_client():
    if not GigaChat or not GIGACHAT_AUTH_KEY:
        raise RuntimeError("GigaChat не настроен: проверьте GIGACHAT_AUTH_KEY и зависимости")
    return GigaChat(
        credentials=GIGACHAT_AUTH_KEY,
        scope=GIGACHAT_SCOPE,
        verify_ssl_certs=GIGACHAT_VERIFY_SSL,
    )

def get_connection():
    return psycopg2.connect(
        host=POSTGRES_HOST,
        port=POSTGRES_PORT,
        dbname=POSTGRES_DB,
        user=POSTGRES_USER,
        password=POSTGRES_PASSWORD,
        connect_timeout=5,
    )

def init_db():
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS leads (
                    id BIGSERIAL PRIMARY KEY,
                    name TEXT NOT NULL,
                    phone TEXT NOT NULL,
                    session_type TEXT NOT NULL,
                    session_date DATE NOT NULL,
                    message TEXT NOT NULL DEFAULT '',
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
            """)
        conn.commit()
    finally:
        conn.close()

@app.on_event("startup")
def startup():
    try:
        init_db()
        print("PostgreSQL: таблица leads проверена")
    except Exception as exc:
        # Keep the API process available; health endpoint will show DB failure.
        print(f"PostgreSQL startup check failed: {exc}")

class ChatMessage(BaseModel):
    role: str
    content: str

class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=5000)
    history: list[ChatMessage] = Field(default_factory=list)

class ChatLeadRequest(BaseModel):
    history: list[ChatMessage] = Field(default_factory=list)
    message: Optional[str] = None

class Lead(BaseModel):
    name: str
    phone: str
    session_type: str
    session_date: date
    message: str = ""

def _giga_chat(messages: list[tuple[str, str]]) -> str:
    client = get_giga_client()
    role_map = {
        "system": MessagesRole.SYSTEM,
        "user": MessagesRole.USER,
        "assistant": MessagesRole.ASSISTANT,
    }
    payload = [
        Messages(role=role_map[role], content=content)
        for role, content in messages
    ]
    response = client.chat(Chat(messages=payload, model=GIGACHAT_MODEL))
    return response.choices[0].message.content.strip()

@app.get("/api/health")
def health():
    db_status = "ok"
    try:
        conn = get_connection()
        conn.close()
    except Exception as exc:
        db_status = f"error: {type(exc).__name__}"
    return {
        "status": "ok" if db_status == "ok" else "degraded",
        "database": db_status,
        "gigachat_configured": bool(GIGACHAT_AUTH_KEY),
    }

@app.post("/api/chat")
def chat(request: ChatRequest):
    try:
        messages: list[tuple[str, str]] = [("system", SYSTEM_PROMPT)]
        for item in request.history[-20:]:
            if item.role in ("user", "assistant") and item.content.strip():
                messages.append((item.role, item.content[:5000]))
        messages.append(("user", request.message))
        answer = _giga_chat(messages)
        return {"reply": answer}
    except Exception as exc:
        print(f"GigaChat error: {type(exc).__name__}: {exc}")
        raise HTTPException(status_code=502, detail="Не удалось получить ответ помощника")

def _history_text(history: list[ChatMessage]) -> str:
    return "\n".join(
        f"{item.role}: {item.content}"
        for item in history
        if item.content.strip()
    )

def _extract_with_gigachat(history_text: str) -> dict[str, Any]:
    prompt = """
Извлеки данные заявки на фотосъёмку из переписки.
Верни только корректный JSON без Markdown и пояснений со следующими ключами:
name, phone, session_type, session_date, time, place, wishes.
Если значение неизвестно, верни пустую строку.
Дату верни в формате YYYY-MM-DD, если год можно определить; иначе оставь исходную дату.
Не выдумывай значения.
"""
    raw = _giga_chat([
        ("system", prompt),
        ("user", history_text[-12000:]),
    ])
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.I)
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end < start:
        raise ValueError("GigaChat не вернул JSON с данными заявки")
    return json.loads(raw[start:end + 1])

def _parse_date(value: str) -> Optional[date]:
    value = (value or "").strip()
    if not value:
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d.%m.%y", "%d.%m"):
        try:
            parsed = datetime.strptime(value, fmt).date()
            if fmt == "%d.%m":
                parsed = parsed.replace(year=date.today().year)
            return parsed
        except ValueError:
            pass
    months = {
        "января": 1, "февраля": 2, "марта": 3, "апреля": 4,
        "мая": 5, "июня": 6, "июля": 7, "августа": 8,
        "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12,
    }
    match = re.search(r"(\d{1,2})\s+([а-яё]+)(?:\s+(\d{4}))?", value.lower())
    if match and match.group(2) in months:
        year = int(match.group(3)) if match.group(3) else date.today().year
        try:
            return date(year, months[match.group(2)], int(match.group(1)))
        except ValueError:
            return None
    return None

def _normalize_session_type(value: str) -> str:
    value = (value or "").strip()
    normalized = value.lower().replace("ё", "е")
    known = {
        "love story": "Love Story",
        "лав стори": "Love Story",
        "лавстори": "Love Story",
        "семейная": "Семейная",
        "семейная фотосессия": "Семейная",
        "детская": "Детская",
        "портретная": "Портретная",
        "индивидуальная": "Индивидуальная",
        "фотопрогулка": "Индивидуальная фотопрогулка",
        "уличная": "Уличная",
        "для портфолио": "Для портфолио",
        "для будущих мам": "Для будущих мам",
        "беременность": "Для будущих мам",
    }
    return known.get(normalized, value)

def send_notification(lead_id: int, lead: Lead):
    if not all((SMTP_HOST, SMTP_USER, SMTP_PASSWORD, NOTIFY_EMAIL)):
        print("SMTP не настроен: уведомление пропущено")
        return
    msg = EmailMessage()
    msg["Subject"] = f"Новая заявка на фотосъёмку №{lead_id}"
    msg["From"] = SMTP_USER
    msg["To"] = NOTIFY_EMAIL
    msg.set_content(
        f"Новая заявка №{lead_id}\n\n"
        f"Имя: {lead.name}\n"
        f"Телефон: {lead.phone}\n"
        f"Тип съёмки: {lead.session_type}\n"
        f"Дата: {lead.session_date}\n"
        f"Дополнительно: {lead.message or 'Не указано'}\n"
    )
    try:
        if SMTP_USE_SSL:
            with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=15) as server:
                server.login(SMTP_USER, SMTP_PASSWORD)
                server.send_message(msg)
        else:
            with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=15) as server:
                server.starttls()
                server.login(SMTP_USER, SMTP_PASSWORD)
                server.send_message(msg)
        print(f"Email уведомление по заявке #{lead_id} отправлено")
    except Exception as exc:
        # A mail failure must not turn a successfully saved lead into an API error.
        print(f"Ошибка отправки email для заявки #{lead_id}: {type(exc).__name__}: {exc}")

def save_lead(lead: Lead) -> int:
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO leads (name, phone, session_type, session_date, message)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING id
                """,
                (lead.name, lead.phone, lead.session_type,
                 lead.session_date, lead.message),
            )
            lead_id = cur.fetchone()[0]
        conn.commit()
        return lead_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

@app.post("/api/chat/lead")
def create_chat_lead(request: ChatLeadRequest):
    if not request.history:
        raise HTTPException(status_code=400, detail="История переписки не передана")
    try:
        data = _extract_with_gigachat(_history_text(request.history))
        name = str(data.get("name", "")).strip()
        phone = str(data.get("phone", "")).strip()
        session_type = _normalize_session_type(str(data.get("session_type", "")))
        session_date = _parse_date(str(data.get("session_date", "")))
        time_raw = str(data.get("time", "")).strip()
        place_raw = str(data.get("place", "")).strip()
        wishes_raw = str(data.get("wishes", "")).strip()

        print(
            "DEBUG LEAD:",
            f"name={name!r}, phone={phone!r}, type={session_type!r}, "
            f"date={session_date!r}, time={time_raw!r}, place={place_raw!r}, "
            f"wishes={wishes_raw!r}",
        )

        if not name or not phone or not session_type:
            raise HTTPException(status_code=400, detail="Не удалось определить имя, телефон или тип съёмки")
        if not session_date:
            raise HTTPException(status_code=400, detail="Не удалось определить дату съёмки")
        if not re.search(r"\d", phone):
            raise HTTPException(status_code=400, detail="Не удалось определить номер телефона")

        parts = []
        if time_raw:
            parts.append(f"Время: {time_raw}")
        if place_raw:
            parts.append(f"Место: {place_raw}")
        if wishes_raw and wishes_raw.lower() not in ("не указаны", "нет", "не указано"):
            parts.append(f"Пожелания: {wishes_raw}")
        message = "; ".join(parts) or "Дополнительные пожелания не указаны"

        lead = Lead(
            name=name,
            phone=phone,
            session_type=session_type,
            session_date=session_date,
            message=message,
        )
        lead_id = save_lead(lead)
        print(f"Сохранена заявка #{lead_id}: {lead.name}")
        send_notification(lead_id, lead)
        return {"status": "ok", "id": lead_id}
    except HTTPException:
        raise
    except Exception as exc:
        print(f"Ошибка создания заявки из чата: {type(exc).__name__}: {exc}")
        raise HTTPException(status_code=500, detail="Не удалось создать заявку")

@app.post("/api/leads")
def create_lead(lead: Lead):
    try:
        lead_id = save_lead(lead)
        print(f"Сохранена заявка #{lead_id}: {lead.name}")
        send_notification(lead_id, lead)
        return {"status": "ok", "id": lead_id}
    except Exception as exc:
        print(f"Ошибка создания заявки: {type(exc).__name__}: {exc}")
        raise HTTPException(status_code=500, detail="Не удалось создать заявку")

@app.get("/api/leads")
def list_leads():
    # Protect this endpoint with network policy/authentication before public deployment.
    try:
        conn = get_connection()
        try:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute("""
                    SELECT id, name, phone, session_type, session_date, message, created_at
                    FROM leads ORDER BY id DESC LIMIT 100
                """)
                rows = cur.fetchall()
                return {"leads": [
                    {**dict(row), "session_date": row["session_date"].isoformat(),
                     "created_at": row["created_at"].isoformat()}
                    for row in rows
                ]}
        finally:
            conn.close()
    except Exception as exc:
        print(f"Ошибка чтения заявок: {type(exc).__name__}: {exc}")
        raise HTTPException(status_code=500, detail="Не удалось получить заявки")
