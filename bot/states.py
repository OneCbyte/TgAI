from aiogram.fsm.state import StatesGroup, State


class ConnectStates(StatesGroup):
    waiting_username = State()


class UnlinkStates(StatesGroup):
    waiting_confirmation = State()


class NewPostStates(StatesGroup):
    collecting_content = State()


class SettingsStates(StatesGroup):
    choosing_topics = State()
    choosing_collect_interval = State()
    choosing_generate_interval = State()
    choosing_mode = State()
    choosing_quiet = State()


class EditDraft(StatesGroup):
    waiting_content = State()
