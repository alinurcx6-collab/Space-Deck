from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

BTN_ADD_CARD = "➕ Добавить карточку"
BTN_REVIEW = "🧠 Повторить"
BTN_STATS = "📊 Статистика"


def get_main_menu_keyboard() -> ReplyKeyboardMarkup:
    """Return the main Reply keyboard with three core actions."""
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=BTN_ADD_CARD)],
            [KeyboardButton(text=BTN_REVIEW), KeyboardButton(text=BTN_STATS)],
        ],
        resize_keyboard=True,
    )


def get_card_front_keyboard(card_id: str, show_hint_btn: bool = True) -> InlineKeyboardMarkup:
    """Return inline controls for the front side of a flashcard."""
    buttons = [
        InlineKeyboardButton(
            text="👀 Показать ответ",
            callback_data=f"show_ans:{card_id}",
        )
    ]
    if show_hint_btn:
        buttons.append(
            InlineKeyboardButton(
                text="💡 Подсказка",
                callback_data=f"hint:{card_id}",
            )
        )
    return InlineKeyboardMarkup(inline_keyboard=[buttons])


def get_card_rating_keyboard(card_id: str) -> InlineKeyboardMarkup:
    """Return spaced repetition self-rating buttons."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="❌ Забыл", callback_data=f"rate:again:{card_id}"),
                InlineKeyboardButton(text="🤔 Трудно", callback_data=f"rate:hard:{card_id}"),
                InlineKeyboardButton(text="✅ Легко", callback_data=f"rate:easy:{card_id}"),
            ]
        ]
    )