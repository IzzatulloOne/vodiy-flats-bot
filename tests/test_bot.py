"""Тесты бота без живого Telegram.

База — временный файл на каждый тест (настоящая flats.db не трогается).
Хендлеры вызываются напрямую с поддельными сообщениями и нажатиями:
проверяем, что бот отвечает, что пишет в базу и в каком состоянии
оставляет пользователя.

Запуск: pytest
"""
import asyncio
import sqlite3
from html.parser import HTMLParser
from types import SimpleNamespace

import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage

import bot
import config
import db

USER_ID = 42

FLATS = [
    # ЖК,            комнат, м²,   этаж, цена $, статус
    ("Vodiy Towers",    1,  42.0,  3,  38_000, "свободна"),  # id 1
    ("Vodiy & Park",    2,  58.5,  5,  52_000, "свободна"),  # id 2
    ("Vodiy Towers",    2,  61.0,  9,  55_000, "бронь"),     # id 3
    ("Fergana Park",    3,  84.0,  7,  74_000, "продана"),   # id 4
    ("Fergana Park",    2,  64.0,  4,  49_000, "свободна"),  # id 5
]


# --- подготовка -----------------------------------------------------------

@pytest.fixture(autouse=True)
def test_db(monkeypatch, tmp_path):
    """Своя пустая база на каждый тест, заполненная FLATS."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init()
    for flat in FLATS:
        db.add_flat(*flat)


@pytest.fixture
def state():
    """Состояние FSM одного пользователя — как его создаёт aiogram."""
    return FSMContext(
        storage=MemoryStorage(),
        key=StorageKey(bot_id=1, chat_id=USER_ID, user_id=USER_ID),
    )


class FakeMessage:
    """Сообщение пользователя: запоминает, что бот ответил."""

    def __init__(self, text=None, contact=None, user_id=USER_ID,
                 full_name="Али Валиев", username="ali"):
        self.text = text
        self.contact = contact
        self.from_user = SimpleNamespace(id=user_id, full_name=full_name, username=username)
        self.sent = []

    async def answer(self, text, **kwargs):
        self.sent.append(text)


class FakeCallback:
    """Нажатие inline-кнопки с данным callback_data."""

    def __init__(self, data):
        self.data = data
        self.message = FakeMessage()
        self.alerts = []

    async def answer(self, text=None, **kwargs):
        self.alerts.append(text)


def parse_html(text):
    """Разобрать сообщение как HTML: вернуть видимый текст и набор тегов."""

    class Parser(HTMLParser):
        def __init__(self):
            super().__init__()
            self.tags, self.text = set(), ""

        def handle_starttag(self, tag, attrs):
            self.tags.add(tag)

        def handle_data(self, data):
            self.text += data

    p = Parser()
    p.feed(text)
    return p.text, p.tags


# --- db.py ----------------------------------------------------------------

def test_search_returns_only_free_flats_cheapest_first():
    prices = [f["price_usd"] for f in db.search_flats()]
    assert prices == [38_000, 49_000, 52_000]  # бронь и продана не попали


def test_search_filters_by_rooms_and_price():
    assert {f["rooms"] for f in db.search_flats(rooms=2)} == {2}
    assert all(f["price_usd"] <= 50_000 for f in db.search_flats(price_max=50_000))


@pytest.mark.parametrize("flat_id, expected", [(1, True), (3, False), (99, False)],
                         ids=["free", "booked", "missing"])
def test_get_free_flat(flat_id, expected):
    assert (db.get_free_flat(flat_id) is not None) == expected


def test_database_rejects_unknown_status():
    with pytest.raises(sqlite3.IntegrityError):
        db.add_flat("Vodiy Towers", 1, 40.0, 2, 30_000, "непонятно")


def test_leads_newest_first_with_flat_data():
    db.add_lead(1, USER_ID, "Первый", "+998901111111")
    db.add_lead(2, USER_ID, "Второй", "+998902222222")
    leads = db.list_leads()
    assert [ld["tg_name"] for ld in leads] == ["Второй", "Первый"]
    assert leads[0]["complex"] == "Vodiy & Park"


# --- bot.py ---------------------------------------------------------------

def test_flat_caption_format():
    text, tags = parse_html(bot.flat_caption(db.get_free_flat(2)))
    assert tags <= {"b"}
    assert "Vodiy & Park" in text
    assert "2-комнатная, 58.5 м²" in text
    assert "$52 000" in text


def test_rooms_button_shows_free_flats():
    callback = FakeCallback("rooms:2")
    asyncio.run(bot.on_rooms(callback))
    header, *cards = callback.message.sent
    assert "<b>2</b>" in header
    assert len(cards) == 2  # двушка в брони не показана


def test_rooms_button_without_results():
    callback = FakeCallback("rooms:4")
    asyncio.run(bot.on_rooms(callback))
    assert callback.message.sent == [
        "По этому фильтру свободных квартир нет 😔 Попробуйте /start."
    ]


def test_apply_free_flat_waits_for_phone(state):
    asyncio.run(bot.on_apply(FakeCallback("apply:1"), state))
    assert asyncio.run(state.get_state()) == bot.ApplyForm.waiting_phone.state
    assert asyncio.run(state.get_data()) == {"flat_id": 1}


@pytest.mark.parametrize("flat_id", [3, 99], ids=["booked", "missing"])
def test_apply_unavailable_flat(flat_id, state):
    callback = FakeCallback(f"apply:{flat_id}")
    asyncio.run(bot.on_apply(callback, state))
    assert callback.alerts == ["Эта квартира уже недоступна."]
    assert asyncio.run(state.get_state()) is None


def test_full_application_flow(state, monkeypatch):
    """Заявка от кнопки до списка менеджера: on_apply → on_phone → /leads."""
    monkeypatch.setattr(config, "ADMIN_IDS", set())
    asyncio.run(bot.on_apply(FakeCallback("apply:2"), state))

    contact = SimpleNamespace(phone_number="+998901234567")
    asyncio.run(bot.on_phone(FakeMessage(contact=contact), state))

    assert asyncio.run(state.get_state()) is None
    lead = db.list_leads()[0]
    assert (lead["phone"], lead["tg_name"]) == ("+998901234567", "Али Валиев (@ali)")

    manager = FakeMessage()
    asyncio.run(bot.cmd_leads(manager))
    text, _ = parse_html(manager.sent[0])
    assert "+998901234567" in text and "Vodiy & Park" in text


def test_message_without_phone_asks_again(state):
    asyncio.run(bot.on_apply(FakeCallback("apply:1"), state))
    sticker = FakeMessage(text=None)  # у стикера нет текста
    asyncio.run(bot.on_phone(sticker, state))
    assert db.list_leads() == []
    assert asyncio.run(state.get_state()) == bot.ApplyForm.waiting_phone.state


def test_leads_escapes_html(monkeypatch):
    """«<» и «&» в имени или телефоне не должны ломать HTML-разметку."""
    monkeypatch.setattr(config, "ADMIN_IDS", set())
    db.add_lead(2, USER_ID, "<Ali> & Co", "<3")
    manager = FakeMessage()
    asyncio.run(bot.cmd_leads(manager))
    text, tags = parse_html(manager.sent[0])
    assert tags <= {"b"}
    assert "<Ali> & Co" in text and "<3" in text


def test_leads_only_for_managers(monkeypatch):
    monkeypatch.setattr(config, "ADMIN_IDS", {1})
    stranger = FakeMessage(user_id=USER_ID)
    asyncio.run(bot.cmd_leads(stranger))
    assert stranger.sent == ["Команда доступна только менеджерам."]

    manager = FakeMessage(user_id=1)
    asyncio.run(bot.cmd_leads(manager))
    assert manager.sent == ["Заявок пока нет."]
