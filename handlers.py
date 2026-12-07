import html
import logging
from datetime import datetime, timezone
from typing import Any

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, ErrorEvent, Message

from bot.keyboards import (
    BTN_ADD_CARD,
    BTN_REVIEW,
    BTN_STATS,
    get_card_front_keyboard,
    get_card_rating_keyboard,
    get_main_menu_keyboard,
)
from services.ai_service import AIServiceError, generate_flashcard
from services.db_service import (
    DBServiceError,
    RatingType,
    create_flashcard,
    get_due_flashcard,
    get_flashcard_by_id,
    get_next_scheduled_review,
    get_user_stats,
    update_flashcard_review,
)

logger = logging.getLogger(__name__)
router = Router()

RATING_LABELS: dict[RatingType, str] = {
    "again": "❌ Забыл",
    "hard": "🤔 Трудно",
    "easy": "✅ Легко",
}


def _format_remaining_time(dt_value: str | datetime) -> str:
    """Format an ISO timestamp or datetime into a readable relative interval."""
    if isinstance(dt_value, str):
        parsed = datetime.fromisoformat(dt_value.replace("Z", "+00:00"))
    else:
        parsed = dt_value

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)

    delta_seconds = max(0, int((parsed - datetime.now(timezone.utc)).total_seconds()))
    if delta_seconds < 60:
        return "меньше минуты"

    minutes = delta_seconds // 60
    if minutes < 60:
        return f"через {minutes} мин"

    hours = minutes // 60
    rem_minutes = minutes % 60
    if hours < 24:
        return f"через {hours} ч {rem_minutes} мин" if rem_minutes else f"через {hours} ч"

    days = hours // 24
    return f"через {days} дн. ({parsed.astimezone(timezone.utc).strftime('%d.%m.%Y %H:%M UTC')})"


def _format_card_front(card: dict[str, Any], include_hint: bool = False) -> str:
    """Render the front side of a flashcard safely with HTML escaping."""
    front = html.escape(str(card.get("front", "")))
    box_level = int(card.get("box_level", 1))
    parts = [
        f"🧠 <b>Повторение</b>  •  📦 Уровень: <b>{box_level}</b>",
        "",
        f"❓ <b>{front}</b>",
    ]
    if include_hint:
        hint = html.escape(str(card.get("hint", "")))
        parts.extend(["", f"💡 <i>Подсказка:</i> {hint}"])
    return "\n".join(parts)


def _format_card_back(card: dict[str, Any]) -> str:
    """Render both sides of a flashcard safely with HTML escaping."""
    front = html.escape(str(card.get("front", "")))
    back = html.escape(str(card.get("back", "")))
    box_level = int(card.get("box_level", 1))
    return (
        f"🧠 <b>Повторение</b>  •  📦 Уровень: <b>{box_level}</b>\n\n"
        f"❓ <b>{front}</b>\n\n"
        f"📖 <b>Ответ:</b>\n{back}"
    )


async def _send_next_due_card(target_message: Message, user_id: int) -> None:
    """Fetch and send the next due card, or report when reviews are complete."""
    card = await get_due_flashcard(user_id)
    if card:
        await target_message.answer(
            _format_card_front(card, include_hint=False),
            reply_markup=get_card_front_keyboard(str(card["id"]), show_hint_btn=True),
        )
        return

    next_review_iso = await get_next_scheduled_review(user_id)
    if next_review_iso:
        when_text = _format_remaining_time(next_review_iso)
        await target_message.answer(
            f"🎉 <b>На сегодня всё повторено!</b>\n\n"
            f"⏰ Ближайшее повторение: <b>{html.escape(when_text)}</b>.",
            reply_markup=get_main_menu_keyboard(),
        )
    else:
        await target_message.answer(
            "📭 У тебя пока нет ни одной карточки.\n\n"
            "Просто отправь мне любой термин, формулу или английское слово, "
            "и я создам первую карточку!",
            reply_markup=get_main_menu_keyboard(),
        )


async def _safe_answer_callback(callback: CallbackQuery, text: str | None = None, show_alert: bool = False) -> None:
    try:
        await callback.answer(text=text, show_alert=show_alert)
    except TelegramBadRequest:
        pass


@router.message(CommandStart())
async def cmd_start(message: Message) -> None:
    await message.answer(
        "👋 <b>Привет! Я твой ИИ-тренажёр с интервальным повторением.</b>\n\n"
        "Отправь мне любой термин, физическую формулу, правило или сложное английское слово — "
        "я автоматически создам карточку (вопрос, объяснение и подсказку) и сохраню её.\n\n"
        "Когда придёт время закреплять материал, нажми <b>«🧠 Повторить»</b> или отправь /review.",
        reply_markup=get_main_menu_keyboard(),
    )


@router.message(Command("review"))
@router.message(F.text == BTN_REVIEW)
async def cmd_review(message: Message) -> None:
    if not message.from_user:
        return

    try:
        await _send_next_due_card(message, message.from_user.id)
    except DBServiceError as exc:
        await message.answer(f"⚠️ {html.escape(str(exc))}")
    except Exception as exc:
        logger.exception("Unexpected error in cmd_review")
        await message.answer(f"⚠️ Не удалось загрузить карточки: {html.escape(str(exc))}")


@router.message(Command("stats"))
@router.message(F.text == BTN_STATS)
async def cmd_stats(message: Message) -> None:
    if not message.from_user:
        return

    try:
        stats = await get_user_stats(message.from_user.id)
        await message.answer(
            "📊 <b>Твоя статистика</b>\n\n"
            f"🗂 Всего карточек: <b>{stats['total']}</b>\n"
            f"🎓 Выучено (уровень ≥ 3): <b>{stats['learned']}</b>\n"
            f"🔥 Ждут повторения сейчас: <b>{stats['due']}</b>",
            reply_markup=get_main_menu_keyboard(),
        )
    except DBServiceError as exc:
        await message.answer(f"⚠️ {html.escape(str(exc))}")
    except Exception as exc:
        logger.exception("Unexpected error in cmd_stats")
        await message.answer(f"⚠️ Не удалось получить статистику: {html.escape(str(exc))}")


@router.message(F.text == BTN_ADD_CARD)
async def btn_add_card(message: Message) -> None:
    await message.answer(
        "✍️ Отправь мне термин, формулу, правило или слово (например, <i>ephemeral</i> или "
        "<i>Второй закон Ньютона</i>) — я создам учебную карточку и добавлю её в твою базу.",
        reply_markup=get_main_menu_keyboard(),
    )


@router.callback_query(F.data.startswith("hint:"))
async def cb_show_hint(callback: CallbackQuery) -> None:
    if not isinstance(callback.message, Message):
        await _safe_answer_callback(callback)
        return

    card_id = (callback.data or "").split(":", maxsplit=1)[1]
    try:
        card = await get_flashcard_by_id(card_id, callback.from_user.id)
        if not card:
            await _safe_answer_callback(callback, "Карточка не найдена.", show_alert=True)
            return

        try:
            await callback.message.edit_text(
                _format_card_front(card, include_hint=True),
                reply_markup=get_card_front_keyboard(card_id, show_hint_btn=False),
            )
        except TelegramBadRequest:
            pass

        await _safe_answer_callback(callback)
    except DBServiceError as exc:
        await _safe_answer_callback(callback, str(exc)[:190], show_alert=True)
    except Exception as exc:
        logger.exception("Unexpected error in cb_show_hint")
        await _safe_answer_callback(callback, f"Ошибка: {exc}"[:190], show_alert=True)


@router.callback_query(F.data.startswith("show_ans:"))
async def cb_show_answer(callback: CallbackQuery) -> None:
    if not isinstance(callback.message, Message):
        await _safe_answer_callback(callback)
        return

    card_id = (callback.data or "").split(":", maxsplit=1)[1]
    try:
        card = await get_flashcard_by_id(card_id, callback.from_user.id)
        if not card:
            await _safe_answer_callback(callback, "Карточка не найдена.", show_alert=True)
            return

        try:
            await callback.message.edit_text(
                _format_card_back(card),
                reply_markup=get_card_rating_keyboard(card_id),
            )
        except TelegramBadRequest:
            pass

        await _safe_answer_callback(callback)
    except DBServiceError as exc:
        await _safe_answer_callback(callback, str(exc)[:190], show_alert=True)
    except Exception as exc:
        logger.exception("Unexpected error in cb_show_answer")
        await _safe_answer_callback(callback, f"Ошибка: {exc}"[:190], show_alert=True)


@router.callback_query(F.data.startswith("rate:"))
async def cb_rate_card(callback: CallbackQuery) -> None:
    if not isinstance(callback.message, Message):
        await _safe_answer_callback(callback)
        return

    parts = (callback.data or "").split(":", maxsplit=2)
    if len(parts) != 3 or parts[1] not in RATING_LABELS:
        await _safe_answer_callback(callback, "Некорректная оценка.", show_alert=True)
        return

    rating: RatingType = parts[1]  # type: ignore[assignment]
    card_id = parts[2]

    try:
        result = await update_flashcard_review(card_id, callback.from_user.id, rating)
        if not result:
            await _safe_answer_callback(callback, "Карточка не найдена.", show_alert=True)
            return

        updated_card, new_box, next_dt = result
        next_when = _format_remaining_time(next_dt)
        rating_label = RATING_LABELS[rating]

        try:
            await callback.message.edit_text(
                f"{_format_card_back(updated_card)}\n\n"
                f"📝 Оценка: <b>{rating_label}</b>  •  "
                f"Новый уровень: <b>{new_box}</b>  •  "
                f"Следующий повтор: <b>{html.escape(next_when)}</b>",
                reply_markup=None,
            )
        except TelegramBadRequest:
            pass

        await _safe_answer_callback(callback)
        await _send_next_due_card(callback.message, callback.from_user.id)
    except DBServiceError as exc:
        await callback.message.answer(f"⚠️ {html.escape(str(exc))}")
        await _safe_answer_callback(callback)
    except Exception as exc:
        logger.exception("Unexpected error in cb_rate_card")
        await callback.message.answer(f"⚠️ Не удалось сохранить оценку: {html.escape(str(exc))}")
        await _safe_answer_callback(callback)


@router.message(F.text & ~F.text.startswith("/"))
async def handle_create_card(message: Message) -> None:
    if not message.from_user or not message.text:
        return

    user_text = message.text.strip()
    if not user_text:
        await message.answer("Отправь непустой текст, чтобы создать карточку.")
        return

    if len(user_text) > 1500:
        await message.answer("⚠️ Запрос слишком длинный. Сократи текст до 1500 символов.")
        return

    status_message = await message.answer("⏳ Генерирую карточку с помощью ИИ...")
    try:
        draft = await generate_flashcard(user_text)
        saved_card = await create_flashcard(
            user_id=message.from_user.id,
            front=draft.front,
            back=draft.back,
            hint=draft.hint,
        )

        card_text = (
            "✅ <b>Карточка создана и сохранена!</b>\n\n"
            f"❓ <b>Вопрос / Термин:</b>\n{html.escape(saved_card['front'])}\n\n"
            f"📖 <b>Ответ:</b>\n{html.escape(saved_card['back'])}\n\n"
            f"💡 <b>Подсказка:</b>\n{html.escape(saved_card['hint'])}\n\n"
            "📦 Уровень: <b>1</b> • Доступна для повторения прямо сейчас (/review)."
        )
        try:
            await status_message.edit_text(card_text)
        except TelegramBadRequest:
            await message.answer(card_text, reply_markup=get_main_menu_keyboard())
    except (AIServiceError, DBServiceError) as exc:
        error_text = f"⚠️ {html.escape(str(exc))}"
        try:
            await status_message.edit_text(error_text)
        except TelegramBadRequest:
            await message.answer(error_text)
    except Exception as exc:
        logger.exception("Unexpected error in handle_create_card")
        error_text = f"⚠️ Произошла непредвиденная ошибка: {html.escape(str(exc))}"
        try:
            await status_message.edit_text(error_text)
        except TelegramBadRequest:
            await message.answer(error_text)


@router.message()
async def handle_unsupported(message: Message) -> None:
    await message.answer(
        "Я понимаю текстовые сообщения и команды меню.\n"
        "Отправь слово, термин или формулу текстом, чтобы создать карточку.",
        reply_markup=get_main_menu_keyboard(),
    )


@router.error()
async def global_error_handler(event: ErrorEvent) -> None:
    logger.exception("Unhandled aiogram error: %s", event.exception)
    msg = event.update.message or (
        event.update.callback_query.message
        if event.update.callback_query and isinstance(event.update.callback_query.message, Message)
        else None
    )
    if msg:
        try:
            await msg.answer(f"⚠️ Внутренняя ошибка бота: {html.escape(str(event.exception))}")
        except Exception:
            pass