"""Telegram-бот: каталог квартир + приём заявок.

Клиент выбирает число комнат, видит свободные квартиры из базы, открывает
карточку и оставляет заявку (делится телефоном). Заявка сохраняется в SQLite,
менеджер смотрит её командой /leads.

Запуск:
    python seed.py      # один раз: создать базу и демо-данные
    python bot.py       # нужен BOT_TOKEN в .env
"""
import asyncio
import html
import logging

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder

import config
import db

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

dp = Dispatcher()


class ApplyForm(StatesGroup):
    """Состояние: ждём телефон клиента после нажатия «Оставить заявку»."""
    waiting_phone = State()


def rooms_keyboard() -> InlineKeyboardMarkup:
    """Выбор числа комнат."""
    kb = InlineKeyboardBuilder()
    for n in (1, 2, 3, 4):
        kb.button(text=f"{n}-комн.", callback_data=f"rooms:{n}")
    kb.button(text="Показать все", callback_data="rooms:0")
    kb.adjust(4, 1)
    return kb.as_markup()


def usd(amount: int) -> str:
    """Цена с пробелами между разрядами: 52000 → $52 000."""
    return f"${amount:,}".replace(",", " ")


def flat_caption(flat) -> str:
    return (
        f"🏢 <b>{html.escape(flat['complex'])}</b>\n"
        f"🛏 {flat['rooms']}-комнатная, {flat['area']:g} м²\n"
        f"🏠 этаж {flat['floor']}\n"
        f"💵 <b>{usd(flat['price_usd'])}</b>"
    )


@dp.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Здравствуйте! Это <b>демо-бот</b> подбора квартир, сделанный для Vodiy House.\n"
        "Каталог тестовый. Выберите количество комнат — покажу свободные варианты.",
        reply_markup=rooms_keyboard(),
    )


@dp.callback_query(F.data.startswith("rooms:"))
async def on_rooms(callback: CallbackQuery):
    rooms = int(callback.data.split(":")[1])
    flats = db.search_flats(rooms=rooms or None)
    await callback.message.answer(
        f"Нашёл свободных квартир: <b>{len(flats)}</b>" if flats
        else "По этому фильтру свободных квартир нет 😔 Попробуйте /start."
    )
    for flat in flats:
        kb = InlineKeyboardBuilder()
        kb.button(text="📝 Оставить заявку", callback_data=f"apply:{flat['id']}")
        await callback.message.answer(flat_caption(flat), reply_markup=kb.as_markup())
    await callback.answer()


@dp.callback_query(F.data.startswith("apply:"))
async def on_apply(callback: CallbackQuery, state: FSMContext):
    flat_id = int(callback.data.split(":")[1])
    flat = db.get_flat(flat_id)
    if flat is None or flat["status"] != "свободна":
        await callback.answer("Эта квартира уже недоступна.", show_alert=True)
        return
    await state.update_data(flat_id=flat_id)
    await state.set_state(ApplyForm.waiting_phone)
    kb = ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="📱 Поделиться телефоном", request_contact=True)]],
        resize_keyboard=True,
        one_time_keyboard=True,
    )
    await callback.message.answer(
        "Оставьте номер телефона — менеджер свяжется с вами.\n"
        "Нажмите кнопку ниже или напишите номер вручную.",
        reply_markup=kb,
    )
    await callback.answer()


@dp.message(ApplyForm.waiting_phone)
async def on_phone(message: Message, state: FSMContext):
    phone = message.contact.phone_number if message.contact else (message.text or "").strip()
    if not phone:
        await message.answer("Не понял номер. Пришлите телефон или нажмите кнопку.")
        return
    data = await state.get_data()
    name = message.from_user.full_name
    if message.from_user.username:
        name += f" (@{message.from_user.username})"
    db.add_lead(data["flat_id"], message.from_user.id, name, phone)
    await state.clear()
    await message.answer(
        "Спасибо! Заявка принята ✅ Менеджер свяжется с вами.\n"
        "Новый поиск — /start.",
        reply_markup=ReplyKeyboardRemove(),
    )


@dp.message(Command("leads"))
async def cmd_leads(message: Message):
    """Для менеджера: последние заявки."""
    if not config.is_admin(message.from_user.id):
        await message.answer("Команда доступна только менеджерам.")
        return
    leads = db.list_leads()
    if not leads:
        await message.answer("Заявок пока нет.")
        return
    # Сообщение уходит с parse_mode=HTML, а имя, телефон и название ЖК —
    # данные извне: без экранирования «<» или «&» в них ломает разметку,
    # и Telegram отклоняет всё сообщение.
    lines = ["<b>Последние заявки:</b>\n"]
    for ld in leads:
        flat = (
            f"{html.escape(ld['complex'])}, {ld['rooms']}-комн., {usd(ld['price_usd'])}"
            if ld["complex"] else "квартира удалена"
        )
        lines.append(
            f"#{ld['id']} · {ld['created_at'][:16]}\n"
            f"  {html.escape(ld['tg_name'] or '—')} · {html.escape(ld['phone'] or '—')}\n"
            f"  {flat}\n"
        )
    await message.answer("\n".join(lines))


async def main():
    if not config.BOT_TOKEN:
        raise SystemExit("Нет BOT_TOKEN. Скопируйте .env.example в .env и впишите токен.")
    db.init()
    if db.count_flats() == 0:
        logging.warning("Каталог пуст — запустите сначала: python seed.py")
    bot = Bot(token=config.BOT_TOKEN, default=_default_props())
    logging.info("Бот запущен.")
    await dp.start_polling(bot)


def _default_props():
    from aiogram.client.default import DefaultBotProperties
    return DefaultBotProperties(parse_mode="HTML")


if __name__ == "__main__":
    asyncio.run(main())
