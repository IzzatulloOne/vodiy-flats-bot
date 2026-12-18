"""Слой базы данных (SQLite).

Две таблицы: квартиры (каталог, «шахматка») и заявки (CRM-лиды).
Соединение открывается на каждый запрос — для нагрузки Telegram-бота этого
достаточно, а код остаётся простым и без глобального состояния.
"""
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

DB_PATH = Path(__file__).parent / "flats.db"


@contextmanager
def connect():
    """Соединение с включёнными внешними ключами и доступом по имени столбца."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init():
    """Создать таблицы, если их ещё нет."""
    with connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS flats (
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                complex   TEXT    NOT NULL,          -- ЖК
                rooms     INTEGER NOT NULL,          -- комнат
                area      REAL    NOT NULL,          -- площадь, м²
                floor     INTEGER NOT NULL,
                price_usd INTEGER NOT NULL,          -- цена, $
                status    TEXT    NOT NULL DEFAULT 'свободна'
                          CHECK (status IN ('свободна', 'бронь', 'продана'))
            );

            CREATE TABLE IF NOT EXISTS leads (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                flat_id    INTEGER REFERENCES flats(id),
                tg_id      INTEGER NOT NULL,          -- id пользователя Telegram
                tg_name    TEXT,                      -- имя/username для связи
                phone      TEXT,
                created_at TEXT    NOT NULL
            );
            """
        )


# --- квартиры -------------------------------------------------------------

def count_flats() -> int:
    with connect() as conn:
        return conn.execute("SELECT COUNT(*) FROM flats").fetchone()[0]


def add_flat(complex_, rooms, area, floor, price_usd, status="свободна"):
    with connect() as conn:
        conn.execute(
            "INSERT INTO flats (complex, rooms, area, floor, price_usd, status) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (complex_, rooms, area, floor, price_usd, status),
        )


def search_flats(rooms=None, price_max=None):
    """Свободные квартиры с фильтром по комнатам и верхней границе цены."""
    sql = "SELECT * FROM flats WHERE status = 'свободна'"
    params = []
    if rooms is not None:
        sql += " AND rooms = ?"
        params.append(rooms)
    if price_max is not None:
        sql += " AND price_usd <= ?"
        params.append(price_max)
    sql += " ORDER BY price_usd"
    with connect() as conn:
        return conn.execute(sql, params).fetchall()


def get_free_flat(flat_id):
    """Квартира, если она свободна; None — если её нет или она уже занята."""
    with connect() as conn:
        return conn.execute(
            "SELECT * FROM flats WHERE id = ? AND status = 'свободна'", (flat_id,)
        ).fetchone()


# --- заявки (CRM) ---------------------------------------------------------

def add_lead(flat_id, tg_id, tg_name, phone):
    with connect() as conn:
        conn.execute(
            "INSERT INTO leads (flat_id, tg_id, tg_name, phone, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (flat_id, tg_id, tg_name, phone, datetime.now().isoformat(timespec="seconds")),
        )


def list_leads(limit=20):
    """Последние заявки с данными квартиры — для менеджера."""
    with connect() as conn:
        return conn.execute(
            """
            SELECT l.id, l.tg_name, l.phone, l.created_at,
                   f.complex, f.rooms, f.area, f.price_usd
            FROM leads l
            LEFT JOIN flats f ON f.id = l.flat_id
            ORDER BY l.id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
