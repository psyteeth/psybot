import datetime
import logging

from telegram.ext import (
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    MessageHandler,
    PicklePersistence,
    filters,
)

from telegram.request import HTTPXRequest

from bot import author_questions, daily_report, db, efir_link, secretary_bot, sent_log
from bot.config import (
    ADMIN_CHAT_ID,
    DAILY_REPORT_HOUR_UTC,
    DAILY_REPORT_MINUTE_UTC,
    PERSISTENCE_PATH,
    STATS_WEEKLY_HOUR_UTC,
    STATS_WEEKLY_MINUTE_UTC,
    STATS_WEEKLY_WEEKDAY,
    TELEGRAM_BOT_TOKEN,
)
from bot.handlers import concept, menu, relationships, teeth

logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)


def build_application():
    if not TELEGRAM_BOT_TOKEN:
        raise RuntimeError("TELEGRAM_BOT_TOKEN не задан")

    db.init_db()

    # Без этого состояние разговоров (ConversationHandler) и user_data живут только в
    # памяти процесса — рестарт (деплой, падение) обнуляет ВСЕ активные разборы для всех
    # пользователей разом, не только у того, кто вызвал рестарт. PicklePersistence переживает
    # рестарт; debounce.py намеренно не кладёт в user_data ничего непикловского (см. его docstring).
    persistence = PicklePersistence(filepath=PERSISTENCE_PATH)
    # LoggingBot пишет всё, что уходит автору, в admin_sent (bot/sent_log.py). Запросы — как у
    # ApplicationBuilder по умолчанию: общий пул на 256 соединений, отдельный для getUpdates.
    sent_log.init()
    bot = sent_log.LoggingBot(
        token=TELEGRAM_BOT_TOKEN,
        request=HTTPXRequest(connection_pool_size=256),
        get_updates_request=HTTPXRequest(),
    )
    application = ApplicationBuilder().bot(bot).persistence(persistence).build()

    # Порядок важен: ветки должны идти до общих /start и текстового фолбэка,
    # чтобы их собственные fallback-обработчики (/cancel, /start, menu:back)
    # успевали перехватить апдейт, пока разговор активен.
    # ТЗ-доп. №8: кнопки «уточню у автора» и реплай автора — раньше веток, в любом состоянии разговора
    for handler in author_questions.handlers():
        application.add_handler(handler, group=-1)
    # «Секретарь созвонов»: ежедневная задача 09:00 UTC, кнопки и реплаи Антона (группы -3…-5),
    # посты тренеров из «Исцеления отношений». Выключен без SECRETARY_ENABLED=1.
    secretary_bot.register(application)
    efir_link.register(application)

    application.add_handler(relationships.conv_handler)
    application.add_handler(teeth.conv_handler)
    application.add_handler(concept.conv_handler)

    # /chatid и /limits — служебные, для админа, нужны в т.ч. внутри групп (узнать id
    # чата, проверить лимиты). Всё остальное — только личка: бот не должен отвечать/вести
    # диалог в чатах, которые используются только как источник проверки членства.
    application.add_handler(CommandHandler("start", menu.start_command, filters=filters.ChatType.PRIVATE))
    application.add_handler(CommandHandler("limits", menu.limits_command))
    application.add_handler(CommandHandler("stats", menu.stats_command))
    application.add_handler(CommandHandler("dialog", menu.dialog_command))
    application.add_handler(CommandHandler("reload", menu.reload_command))
    application.add_handler(CommandHandler("stats_funnel", menu.stats_funnel_command))
    application.add_handler(CommandHandler("daily", daily_command))
    application.add_handler(CommandHandler("export", menu.export_command))
    application.add_handler(CommandHandler("links", menu.links_command))
    application.add_handler(CommandHandler("chatid", menu.chatid_command))
    application.add_handler(CommandHandler("send", menu.send_command))
    application.add_handler(
        CallbackQueryHandler(menu.back_to_menu_callback, pattern="^menu:back$")
    )
    application.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND & filters.ChatType.PRIVATE, menu.fallback_text)
    )

    application.job_queue.run_daily(
        menu.weekly_stats_job,
        time=datetime.time(hour=STATS_WEEKLY_HOUR_UTC, minute=STATS_WEEKLY_MINUTE_UTC, tzinfo=datetime.timezone.utc),
        days=(STATS_WEEKLY_WEEKDAY,),
        name="weekly_stats",
    )

    application.job_queue.run_daily(
        daily_report.daily_job,
        time=datetime.time(hour=DAILY_REPORT_HOUR_UTC, minute=DAILY_REPORT_MINUTE_UTC, tzinfo=datetime.timezone.utc),
        name="daily_report",
    )

    return application


async def daily_command(update, context) -> None:
    """/daily [часы] — ежедневный отчёт по запросу, только для админа."""
    if not ADMIN_CHAT_ID or str(update.effective_user.id) != str(ADMIN_CHAT_ID):
        return
    hours = 24
    if context.args and context.args[0].isdigit():
        hours = max(1, min(int(context.args[0]), 24 * 31))
    await update.effective_message.reply_text("Собираю отчёт, это минута-две…")
    await daily_report.send(context.bot, update.effective_chat.id, hours)


def main() -> None:
    application = build_application()
    logger.info("Бот запускается (long polling)")
    application.run_polling(allowed_updates=["message", "callback_query"])


if __name__ == "__main__":
    main()
