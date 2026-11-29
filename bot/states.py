from aiogram.fsm.state import StatesGroup, State


class ConnectStates(StatesGroup):
    waiting_username = State()


class SettingsStates(StatesGroup):
    choosing_topics = State()
    choosing_collect_interval = State()
    choosing_generate_interval = State()
    choosing_mode = State()
