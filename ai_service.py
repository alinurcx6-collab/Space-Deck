import asyncio
import json
import os
import re

from google import genai
from google.genai import types
from pydantic import BaseModel, Field, field_validator

LLM_TIMEOUT_SECONDS = 8.0
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"

SYSTEM_PROMPT = """Ты — эксперт-преподаватель и составитель карточек для интервального повторения (Spaced Repetition).
Пользователь присылает термин, физическую формулу, правило или сложное английское слово (например, для SAT/IELTS).
Твоя задача — создать лаконичную, точную и полезную учебную карточку.

Верни ответ СТРОГО в формате JSON с тремя строковыми полями:
- "front": вопрос или термин для проверки знаний (если это английское слово — можно указать слово и часть речи; если формула — название закона/явления или вопрос "Как выглядит формула ...?").
- "back": краткое, понятное объяснение/перевод и один наглядный пример использования или сама формула с расшифровкой переменных.
- "hint": короткая подсказка (1 фраза, ассоциация, этимология или намёк, не раскрывающий ответ полностью).

Пиши на русском языке (для английских слов — перевод и объяснение на русском, а пример предложения на английском с переводом).
Никакого текста вне JSON."""


class AIServiceError(Exception):
    """Raised when LLM card generation or JSON parsing fails."""


class FlashcardDraft(BaseModel):
    """Validated structure for a generated flashcard."""

    front: str = Field(..., min_length=1, max_length=600)
    back: str = Field(..., min_length=1, max_length=1800)
    hint: str = Field(..., min_length=1, max_length=400)

    @field_validator("front", "back", "hint", mode="before")
    @classmethod
    def _strip_text(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("Field must be a string")
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field must not be empty")
        return cleaned


def _extract_json_payload(raw_text: str) -> str:
    """Strip optional markdown code fences around JSON output."""
    text = raw_text.strip()
    fence_match = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, flags=re.DOTALL | re.IGNORECASE)
    if fence_match:
        return fence_match.group(1).strip()
    return text


async def generate_flashcard(user_input: str) -> FlashcardDraft:
    """Generate a structured flashcard from user input via Gemini API."""
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise AIServiceError("Не задана переменная окружения GEMINI_API_KEY.")

    model_name = os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL)
    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(timeout=int(LLM_TIMEOUT_SECONDS * 1000)),
    )

    try:
        response = await asyncio.wait_for(
            client.aio.models.generate_content(
                model=model_name,
                contents=f"Создай учебную карточку для: {user_input.strip()}",
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM_PROMPT,
                    response_mime_type="application/json",
                    response_schema=FlashcardDraft,
                    temperature=0.2,
                ),
            ),
            timeout=LLM_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError as exc:
        raise AIServiceError("ИИ-сервис не успел ответить за 8 секунд. Попробуй ещё раз.") from exc
    except Exception as exc:
        raise AIServiceError(f"Ошибка при обращении к Gemini API: {exc}") from exc

    raw_text = response.text
    if not raw_text:
        raise AIServiceError("ИИ-сервис вернул пустой ответ.")

    try:
        payload = _extract_json_payload(raw_text)
        data = json.loads(payload)
        return FlashcardDraft.model_validate(data)
    except Exception as exc:
        raise AIServiceError("Не удалось разобрать JSON-ответ от ИИ. Попробуй переформулировать запрос.") from exc