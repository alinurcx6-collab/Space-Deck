import asyncio
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from supabase import AsyncClient, acreate_client

RatingType = Literal["again", "hard", "easy"]
MAX_EASY_EXPONENT = 10


class DBServiceError(Exception):
    """Raised when a Supabase operation fails or configuration is missing."""


async def _get_client() -> AsyncClient:
    """Create a per-request async Supabase client bound to the active event loop."""
    url = os.getenv("SUPABASE_URL")
    key = os.getenv("SUPABASE_KEY")
    if not url or not key:
        raise DBServiceError("Не заданы переменные окружения SUPABASE_URL или SUPABASE_KEY.")

    try:
        return await acreate_client(url, key)
    except Exception as exc:
        raise DBServiceError(f"Не удалось инициализировать клиент Supabase: {exc}") from exc


async def _close_client(client: AsyncClient) -> None:
    """Safely close underlying HTTP transport if supported by the SDK version."""
    postgrest = getattr(client, "postgrest", None)
    aclose = getattr(postgrest, "aclose", None)
    if callable(aclose):
        try:
            await aclose()
        except Exception:
            pass


def _validate_uuid(card_id: str) -> str:
    try:
        return str(uuid.UUID(card_id))
    except ValueError as exc:
        raise DBServiceError("Некорректный идентификатор карточки.") from exc


def calculate_next_review(
    current_box_level: int,
    rating: RatingType,
    now: datetime | None = None,
) -> tuple[int, datetime]:
    """Calculate the next box level and review timestamp using Leitner/SM-2 intervals."""
    current_time = now or datetime.now(timezone.utc)
    safe_box = max(int(current_box_level), 1)

    if rating == "again":
        return 1, current_time + timedelta(minutes=10)
    if rating == "hard":
        return safe_box, current_time + timedelta(days=1)
    if rating == "easy":
        days = 2 ** min(safe_box, MAX_EASY_EXPONENT)
        return safe_box + 1, current_time + timedelta(days=days)

    raise ValueError(f"Неизвестная оценка повторения: {rating}")


async def create_flashcard(user_id: int, front: str, back: str, hint: str) -> dict[str, Any]:
    """Insert a new flashcard at box_level=1 scheduled for immediate review."""
    client = await _get_client()
    try:
        now_iso = datetime.now(timezone.utc).isoformat()
        response = await (
            client.table("flashcards")
            .insert(
                {
                    "user_id": user_id,
                    "front": front,
                    "back": back,
                    "hint": hint,
                    "box_level": 1,
                    "next_review_at": now_iso,
                }
            )
            .execute()
        )
        if not response.data:
            raise DBServiceError("Supabase не вернул созданную карточку.")
        return response.data[0]
    except DBServiceError:
        raise
    except Exception as exc:
        raise DBServiceError(f"Ошибка сохранения карточки в БД: {exc}") from exc
    finally:
        await _close_client(client)


async def get_due_flashcard(user_id: int) -> dict[str, Any] | None:
    """Return the oldest due flashcard for the user where next_review_at <= now()."""
    client = await _get_client()
    try:
        now_iso = datetime.now(timezone.utc).isoformat()
        response = await (
            client.table("flashcards")
            .select("*")
            .eq("user_id", user_id)
            .lte("next_review_at", now_iso)
            .order("next_review_at", desc=False)
            .order("created_at", desc=False)
            .limit(1)
            .execute()
        )
        return response.data[0] if response.data else None
    except Exception as exc:
        raise DBServiceError(f"Ошибка получения карточки на повторение: {exc}") from exc
    finally:
        await _close_client(client)


async def get_next_scheduled_review(user_id: int) -> str | None:
    """Return the nearest upcoming next_review_at timestamp for the user, if any."""
    client = await _get_client()
    try:
        now_iso = datetime.now(timezone.utc).isoformat()
        response = await (
            client.table("flashcards")
            .select("next_review_at")
            .eq("user_id", user_id)
            .gt("next_review_at", now_iso)
            .order("next_review_at", desc=False)
            .limit(1)
            .execute()
        )
        if not response.data:
            return None
        return response.data[0]["next_review_at"]
    except Exception as exc:
        raise DBServiceError(f"Ошибка получения времени следующего повторения: {exc}") from exc
    finally:
        await _close_client(client)


async def get_flashcard_by_id(card_id: str, user_id: int) -> dict[str, Any] | None:
    """Fetch a single flashcard scoped to the owning Telegram user."""
    valid_id = _validate_uuid(card_id)
    client = await _get_client()
    try:
        response = await (
            client.table("flashcards")
            .select("*")
            .eq("id", valid_id)
            .eq("user_id", user_id)
            .limit(1)
            .execute()
        )
        return response.data[0] if response.data else None
    except Exception as exc:
        raise DBServiceError(f"Ошибка чтения карточки из БД: {exc}") from exc
    finally:
        await _close_client(client)


async def update_flashcard_review(
    card_id: str,
    user_id: int,
    rating: RatingType,
) -> tuple[dict[str, Any], int, datetime] | None:
    """Update box_level and next_review_at based on the user's self-rating."""
    valid_id = _validate_uuid(card_id)
    client = await _get_client()
    try:
        existing_res = await (
            client.table("flashcards")
            .select("*")
            .eq("id", valid_id)
            .eq("user_id", user_id)
            .limit(1)
            .execute()
        )
        if not existing_res.data:
            return None

        card = existing_res.data[0]
        new_box, next_dt = calculate_next_review(card.get("box_level", 1), rating)

        update_res = await (
            client.table("flashcards")
            .update(
                {
                    "box_level": new_box,
                    "next_review_at": next_dt.isoformat(),
                }
            )
            .eq("id", valid_id)
            .eq("user_id", user_id)
            .execute()
        )
        updated_card = update_res.data[0] if update_res.data else {**card, "box_level": new_box}
        return updated_card, new_box, next_dt
    except DBServiceError:
        raise
    except Exception as exc:
        raise DBServiceError(f"Ошибка обновления прогресса карточки: {exc}") from exc
    finally:
        await _close_client(client)


async def get_user_stats(user_id: int) -> dict[str, int]:
    """Return total, learned (box_level >= 3), and currently due card counts."""
    client = await _get_client()
    try:
        now_iso = datetime.now(timezone.utc).isoformat()
        total_query = (
            client.table("flashcards")
            .select("id", count="exact", head=True)
            .eq("user_id", user_id)
            .execute()
        )
        learned_query = (
            client.table("flashcards")
            .select("id", count="exact", head=True)
            .eq("user_id", user_id)
            .gte("box_level", 3)
            .execute()
        )
        due_query = (
            client.table("flashcards")
            .select("id", count="exact", head=True)
            .eq("user_id", user_id)
            .lte("next_review_at", now_iso)
            .execute()
        )

        total_res, learned_res, due_res = await asyncio.gather(total_query, learned_query, due_query)
        return {
            "total": total_res.count or 0,
            "learned": learned_res.count or 0,
            "due": due_res.count or 0,
        }
    except Exception as exc:
        raise DBServiceError(f"Ошибка загрузки статистики: {exc}") from exc
    finally:
        await _close_client(client)