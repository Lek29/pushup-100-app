import asyncio

from aiogram import Bot, Dispatcher
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.bot.handlers import router
from app.bot.scheduler import run_once
from app.config import settings


async def main() -> None:
    if not settings.bot_token.strip():
        raise SystemExit("BOT_TOKEN is empty")
    bot = Bot(settings.bot_token)
    dp = Dispatcher()
    dp.include_router(router)
    scheduler = AsyncIOScheduler()
    scheduler.add_job(run_once, "interval", minutes=5, args=[bot])
    scheduler.start()
    await run_once(bot)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
