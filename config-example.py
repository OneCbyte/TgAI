"""Шаблон локального config.py; заполните секреты и не коммитьте файл."""

BOT_TOKEN = ""  # Telegram bot token
PROXY_URL = None  # Например: "http://user:password@host:port"; необязательно
MYSQL_DSN = "mysql+asyncmy://tgai:tgai@localhost:3306/tgai"
REDIS_URL = "redis://localhost:6379/0"
DEEPSEEK_API_KEY = ""  # Ключ DeepSeek
DEEPSEEK_BASE_URL = "https://api.deepseek.com"
DEEPSEEK_MODEL = "deepseek-chat"
USE_STUBS = True  # True = заглушки, False = боевые реализации
