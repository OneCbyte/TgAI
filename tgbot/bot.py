import asyncio
import logging
from datetime import datetime, timedelta
import aiohttp
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

# --- НАСТРОЙКИ ---
BOT_TOKEN = "9288342320:AAGFLPQYCWNHecuEhY2uDymBfG65-vd4gnk"
CHANNEL_ID = "@ваш_канал"
POST_INTERVAL = 900  # Проверка новых новостей каждые 15 минут

# Укажите полный адрес прокси с портом (например, http://ip:port или socks5://user:pass@ip:port)
# Если прокси не нужен, установите PROXY_URL = None
PROXY_URL = "http://user325184:q5ednk@193.111.152.89:5014"

logging.basicConfig(level=logging.INFO)

session = AiohttpSession(proxy=PROXY_URL) if PROXY_URL else None
bot = Bot(token=BOT_TOKEN, session=session)
dp = Dispatcher()

RUBRICS = {
    "0": "🌐 Все рубрики",
    "1": "🇷🇺 Россия",
    "2": "🌍 Мир",
    "4": "💰 Экономика",
    "8": "⚽ Спорт",
    "5": "🔬 Наука и техника",
    "3": "🏛️ Силовые структуры",
    "7": "🎭 Культура",
}

posted_docids = set()


class AsyncLentaParser:
    def __init__(self):
        self.base_url = "https://lenta.ru"

    async def get_news(self, query: str = "", size: int = 5, bloc: str = "0") -> list:
        date_to = datetime.now().strftime("%Y-%m-%d")
        date_from = (datetime.now() - timedelta(days=3)).strftime("%Y-%m-%d")

        params = {
            "from": "0",
            "size": str(size),
            "sort": "2",
            "title_only": "0",
            "domain": "1",
            "modified,format": "yyyy-MM-dd",
            "modified,from": date_from,
            "modified,to": date_to,
            "query": query,
        }

        if bloc != "0":
            params["bloc"] = bloc

        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept": "application/json",
        }

        try:
            async with aiohttp.ClientSession() as http_session:
                async with http_session.get(self.base_url, params=params, headers=headers) as resp:
                    if resp.status == 200:
                        data = await resp.json(content_type=None)
                        return data.get("matches", [])
        except Exception as e:
            logging.error(f"Ошибка при получении новостей: {e}")
        return []


parser = AsyncLentaParser()


def format_news_item(item: dict) -> tuple[str, str | None, InlineKeyboardMarkup]:
    title = item.get("title", "Без заголовка")
    url = item.get("url", "https://lenta.ru")
    image_url = item.get("image_url")
    pubdate = item.get("pubdate")

    date_str = ""
    if pubdate:
        dt = datetime.fromtimestamp(pubdate)
        date_str = f"🕒 <i>{dt.strftime('%d.%m.%Y %H:%M')}</i>\n\n"

    caption = f"{date_str}<b>{title}</b>"
    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="Читать на Lenta.ru 🔗", url=url)]]
    )
    return caption, image_url, keyboard


def get_rubrics_keyboard() -> InlineKeyboardMarkup:
    buttons = [
        [InlineKeyboardButton(text="🔥 Последняя новость", callback_data="last_news")]
    ]
    row = []
    for bloc_id, name in RUBRICS.items():
        row.append(InlineKeyboardButton(text=name, callback_data=f"rubric_{bloc_id}"))
        if len(row) == 2:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)
    return InlineKeyboardMarkup(inline_keyboard=buttons)


async def send_article_safe(chat_id: int | str, item: dict):
    caption, image_url, keyboard = format_news_item(item)
    try:
        if image_url:
            await bot.send_photo(
                chat_id=chat_id,
                photo=image_url,
                caption=caption,
                parse_mode="HTML",
                reply_markup=keyboard,
            )
        else:
            await bot.send_message(
                chat_id=chat_id, text=caption, parse_mode="HTML", reply_markup=keyboard
            )
    except Exception as e:
        logging.warning(f"Не удалось отправить фото ({e}), отправляю текстом.")
        await bot.send_message(
            chat_id=chat_id, text=caption, parse_mode="HTML", reply_markup=keyboard
        )


# --- ОБРАБОТЧИКИ КОМАНД ---

@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    text = (
        "Привет! Я новостной бот Lenta.ru.\n\n"
        "• <code>/last</code> — получить самую свежую новость\n"
        "• <code>/rubrics</code> — выбрать рубрику\n"
        "• <code>/search слово</code> — поиск по ключевому слову"
    )
    await message.answer(text, parse_mode="HTML", reply_markup=get_rubrics_keyboard())


@dp.message(Command("last"))
async def cmd_last(message: types.Message):
    articles = await parser.get_news(size=1)
    if not articles:
        await message.answer("Не удалось получить последнюю новость. Попробуйте позже.")
        return
    await send_article_safe(message.chat.id, articles[0])


@dp.callback_query(F.data == "last_news")
async def process_last_callback(callback: types.CallbackQuery):
    await callback.answer("Загружаю последнюю новость...")
    articles = await parser.get_news(size=1)
    if not articles:
        await callback.message.answer("Не удалось получить последнюю новость.")
        return
    await send_article_safe(callback.message.chat.id, articles[0])


@dp.message(Command("rubrics"))
async def cmd_rubrics(message: types.Message):
    await message.answer("Выберите рубрику:", reply_markup=get_rubrics_keyboard())


@dp.callback_query(F.data.startswith("rubric_"))
async def process_rubric_callback(callback: types.CallbackQuery):
    bloc_id = callback.data.split("_")[1]
    rubric_name = RUBRICS.get(bloc_id, "Новости")

    await callback.answer(f"Загружаю: {rubric_name}")
    await callback.message.answer(
        f"⏳ Загружаю свежие новости из раздела <b>{rubric_name}</b>...", parse_mode="HTML"
    )

    articles = await parser.get_news(query="", size=5, bloc=bloc_id)
    if not articles:
        await callback.message.answer("В этой рубрике пока нет свежих новостей.")
        return

    for item in articles:
        await send_article_safe(callback.message.chat.id, item)
        await asyncio.sleep(0.4)


@dp.message(Command("search"))
async def cmd_search(message: types.Message):
    args = message.text.split(maxsplit=1)
    if len(args) < 2:
        await message.answer(
            "Укажите запрос. Пример: <code>/search нефть</code>", parse_mode="HTML"
        )
        return

    query = args[1]
    await message.answer(f"🔍 Ищу новости по запросу: <b>{query}</b>...", parse_mode="HTML")
    articles = await parser.get_news(query=query, size=5)

    if not articles:
        await message.answer("По вашему запросу ничего не найдено.")
        return

    for item in articles:
        await send_article_safe(message.chat.id, item)
        await asyncio.sleep(0.4)


# --- ФОНОВЫЙ АВТОПОСТИНГ В КАНАЛ ---

async def scheduled_autopost():
    logging.info("Запущен фоновый автопостинг...")
    initial_articles = await parser.get_news(size=10)
    for item in initial_articles:
        if "docid" in item:
            posted_docids.add(item["docid"])

    while True:
        await asyncio.sleep(POST_INTERVAL)
        try:
            articles = await parser.get_news(size=5, bloc="0")
            for item in reversed(articles):
                docid = item.get("docid")
                if docid and docid not in posted_docids:
                    await send_article_safe(CHANNEL_ID, item)
                    posted_docids.add(docid)
                    logging.info(f"Опубликована новость ID {docid} в {CHANNEL_ID}")
                    await asyncio.sleep(2)

            if len(posted_docids) > 500:
                posted_docids.clear()

        except Exception as e:
            logging.error(f"Ошибка при автопостинге: {e}")


async def main():
    asyncio.create_task(scheduled_autopost())
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
