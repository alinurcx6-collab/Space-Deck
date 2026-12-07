import logging
import os
import sys
from pathlib import Path

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import Update
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from bot.handlers import router  # noqa: E402

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(title="Spaced Repetition AI Telegram Bot")

dp = Dispatcher()
dp.include_router(router)


@app.get("/")
async def healthcheck() -> dict[str, str]:
    """Healthcheck endpoint for Vercel deployment verification."""
    return {"status": "ok", "service": "spaced-repetition-bot"}


@app.post("/webhook")
async def telegram_webhook(request: Request) -> JSONResponse:
    """Handle incoming Telegram webhook updates in a strictly stateless manner."""
    expected_secret = os.getenv("TELEGRAM_WEBHOOK_SECRET")
    if expected_secret:
        received_secret = request.headers.get("X-Telegram-Bot-Api-Secret-Token")
        if received_secret != expected_secret:
            logger.warning("Rejected webhook request with invalid secret token")
            return JSONResponse({"ok": False, "error": "invalid secret"}, status_code=200)

    bot_token = os.getenv("BOT_TOKEN")
    if not bot_token:
        logger.error("BOT_TOKEN environment variable is missing")
        return JSONResponse({"ok": False, "error": "BOT_TOKEN is missing"}, status_code=200)

    bot = Bot(
        token=bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    try:
        payload = await request.json()
        update = Update.model_validate(payload, context={"bot": bot})
        await dp.feed_update(bot, update)
    except Exception:
        logger.exception("Failed to process Telegram webhook update")
    finally:
        await bot.session.close()

    # Always return 200 OK so Telegram does not endlessly retry failed updates.
    return JSONResponse({"ok": True}, status_code=200)