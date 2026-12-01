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
    choosing_collect_interval_custom = State()
    choosing_generate_interval = State()
    choosing_generate_interval_custom = State()
    choosing_generate_batch = State()
    choosing_mode = State()
    choosing_quiet = State()
    choosing_quiet_custom = State()
    choosing_source_links = State()


class ContentStates(StatesGroup):
    waiting_length_custom = State()
    waiting_block_title = State()
    waiting_block_body = State()


class EditDraft(StatesGroup):
    waiting_content = State()
