from aiogram.types import BotCommand


BOT_COMMANDS = [
    BotCommand(command="start", description="Главное меню"),
    BotCommand(command="sleep", description="Режим сна: пауза автогенерации"),
    BotCommand(command="settings", description="Настройки канала"),
]


__all__ = ["BOT_COMMANDS"]
