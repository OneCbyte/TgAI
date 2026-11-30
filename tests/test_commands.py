from bot.commands import BOT_COMMANDS


def test_telegram_menu_shows_only_main_commands():
    assert [command.command for command in BOT_COMMANDS] == [
        "start",
        "sleep",
        "settings",
    ]
