from aiogram.fsm.state import StatesGroup, State


class ConnectStates(StatesGroup):
    waiting_username = State()


class UnlinkStates(StatesGroup):
    waiting_confirmation = State()


class NewPostStates(StatesGroup):
    collecting_content = State()


class SettingsStates(StatesGroup):
    choosing_topics = State()
    schedule_menu = State()
    choosing_generate_interval = State()
    choosing_generate_interval_custom = State()
    choosing_quiet = State()
    choosing_quiet_custom = State()
    choosing_source_links = State()
    choosing_publication = State()
    choosing_publication_batch = State()


class ContentStates(StatesGroup):
    waiting_length_custom = State()
    waiting_block_title = State()
    waiting_block_body = State()


class EditDraft(StatesGroup):
    waiting_content = State()


class SourceStates(StatesGroup):
    waiting_username = State()
    confirming_add = State()
    confirming_delete = State()


class CustomTopicStates(StatesGroup):
    waiting_name = State()
    waiting_description = State()
    choosing_scope = State()
    choosing_broad_topics = State()
    choosing_keywords = State()
    waiting_keywords_edit = State()
    choosing_strictness = State()
    preview = State()
    waiting_feedback_numbers = State()
    confirming_delete = State()
