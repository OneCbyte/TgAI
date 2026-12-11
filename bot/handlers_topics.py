import html
import logging
import re
from types import SimpleNamespace

from aiogram import F, Router, types
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext

from bot import keyboards_topics as kb
from bot import menu as menu_ui
from bot.deps import session_factory
from bot.states import CustomTopicStates
from bot.topic_keywords import (
    generate_topic_keywords,
    parse_manual_keywords,
    profile_to_data,
)
from bot.topic_templates import TopicTemplateError, load_topic_templates
from bot.ui import callback_int, safe_edit_text
from db import repos
from db.repos_custom_topics import (
    CustomTopicLimitExceeded,
    CustomTopicTemplateExists,
)
from llm.deepseek import build_generator_client, build_grouper_client
from routing.matcher import select_candidates
from routing.service import filter_by_strictness, verify_candidates


logger = logging.getLogger(__name__)
router = Router()

TOPIC_PREVIEW_LIMIT = 20
TOPIC_DESCRIPTION_MIN = 80
PREVIEW_CHUNK_CHARS = 3200

STATUS_LABELS = {
    "active": "активна",
    "paused": "пауза",
    "draft": "черновик",
}
STATUS_EMOJI = {
    "active": "🟢",
    "paused": "⏸",
    "draft": "📝",
}
STRICTNESS_LABELS = {
    "wider": "шире",
    "norm": "норм",
    "narrower": "уже",
}
def _truncate(value: str, limit: int = 48) -> str:
    value = " ".join(value.split())
    if len(value) <= limit:
        return value
    return value[: limit - 1].rstrip() + "…"


def _last_match_label(value, timezone_name: str | None) -> str:
    if value is None:
        return "нет данных"
    return menu_ui.format_local_dt(value, timezone_name, empty="нет данных")


async def _context(user, chat_id: int) -> dict:
    async with session_factory() as session:
        context = await menu_ui.load_menu_context(session, user, chat_id)
        await session.commit()
    return context


def _role_allowed(context: dict) -> bool:
    return context.get("role") in ("owner", "admin")


async def _access_callback(callback: types.CallbackQuery) -> dict | None:
    context = await _context(callback.from_user, callback.message.chat.id)
    if context["channel"] is None:
        await callback.answer("Сначала подключите канал", show_alert=True)
        return None
    if not _role_allowed(context):
        await callback.answer(
            "Темы доступны владельцу и администратору канала",
            show_alert=True,
        )
        return None
    return context


async def _state_context(
    state: FSMContext,
    user,
    chat_id: int,
) -> tuple[dict, dict] | None:
    data = await state.get_data()
    context = await _context(user, chat_id)
    if (
        context["channel"] is None
        or context["channel"].id != data.get("channel_id")
        or not _role_allowed(context)
    ):
        return None
    return data, context


def _edit(callback: types.CallbackQuery, text: str, markup=None) -> None:
    return safe_edit_text(
        callback.message,
        text,
        reply_markup=markup,
        parse_mode="HTML",
    )


def _channel_hint(context: dict) -> str:
    return menu_ui.format_hint(
        "«" + html.escape(menu_ui.channel_label(context["channel"])) + "»"
    )


def _own_topics_count(topics: list) -> int:
    return sum(1 for topic in topics if topic.template_code is None)


def _template_topics_count(topics: list) -> int:
    return sum(1 for topic in topics if topic.template_code is not None)


def _template_badge(topic) -> str:
    return " · 🏷 шаблон" if topic.template_code else ""


def _template_short_description(description: str) -> str:
    return _truncate(" ".join(description.split()), 120)


async def _load_templates_safely() -> tuple[list, str | None]:
    try:
        return load_topic_templates(), None
    except TopicTemplateError as exc:
        logger.warning("Шаблоны тем недоступны: %s", exc)
        return [], str(exc)


def _scope_label(scope_mode: str, rubric_names: list[str]) -> str:
    if scope_mode == "broad":
        if not rubric_names:
            return "broad · рубрики не выбраны"
        return "broad · " + ", ".join(
            html.escape(name) for name in rubric_names[:4]
        )
    return "ALL · все источники"


def _rubric_names_by_topic(
    broad_map: dict[int, set[int]],
    names: dict[int, str],
) -> dict[int, list[str]]:
    return {
        topic_id: [
            names[rubric_id]
            for rubric_id in sorted(rubric_ids)
            if rubric_id in names
        ]
        for topic_id, rubric_ids in broad_map.items()
    }


async def _render_topics_list(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> bool:
    await state.clear()
    context = await _access_callback(callback)
    if context is None:
        return False
    channel = context["channel"]
    async with session_factory() as session:
        topics = await repos.list_custom_topics(session, channel.id)
        topic_ids = [topic.id for topic in topics]
        last_matches = await repos.get_custom_topics_last_match(
            session,
            topic_ids,
        )
        broad_map = await repos.get_custom_topic_topic_ids(
            session,
            topic_ids,
        )
        broad_topics = await repos.list_broad_topics(session)
        await session.commit()
    templates, template_error = await _load_templates_safely()
    own_count = _own_topics_count(topics)
    template_count = _template_topics_count(topics)
    added_codes = {
        topic.template_code
        for topic in topics
        if topic.template_code is not None
    }
    can_add_template = any(
        template.code not in added_codes for template in templates
    )
    can_create = (
        own_count < repos.CUSTOM_TOPICS_LIMIT or can_add_template
    )
    names = {topic.id: topic.name_ru for topic in broad_topics}
    rubric_names = _rubric_names_by_topic(broad_map, names)

    lines = [
        "🗂 <b>Мои темы</b>",
        _channel_hint(context),
        "",
        f"<b>Своих тем: {own_count} из {repos.CUSTOM_TOPICS_LIMIT}"
        f" · Из шаблонов: {template_count}</b>",
        menu_ui.format_hint(
            f"Доступ: {menu_ui.role_label(context['role'])}. "
            "Создавать и править темы могут владелец и администратор."
        ),
    ]
    if template_error:
        lines.append(
            menu_ui.format_hint(
                "Шаблоны тем временно недоступны; своя тема создаётся."
            )
        )
    if not topics:
        lines.extend(
            [
                "",
                "<blockquote>Тем пока нет. Создайте первую — бот будет "
                "отбирать события по описанию и ключам.</blockquote>",
            ]
        )
    else:
        list_lines = []
        for index, topic in enumerate(topics, start=1):
            last_match = _last_match_label(
                last_matches.get(topic.id),
                context.get("timezone"),
            )
            list_lines.append(
                f"{index}. <b>{html.escape(topic.name)}</b>"
                f"{_template_badge(topic)} — "
                f"{STATUS_LABELS.get(topic.status, topic.status)} · "
                f"{_scope_label(topic.scope_mode, rubric_names.get(topic.id, []))} · "
                f"{STRICTNESS_LABELS.get(topic.strictness, topic.strictness)} · "
                f"{last_match}"
            )
        lines.extend(["", "<blockquote>" + "\n".join(list_lines) + "</blockquote>"])

    items = [
        (
            f"{STATUS_EMOJI.get(topic.status, '•')} "
            f"{_truncate(topic.name)}"
            + (" 🏷" if topic.template_code else ""),
            f"{kb.TOPIC_OPEN_PREFIX}{topic.id}",
        )
        for topic in topics
    ]
    await _edit(
        callback,
        "\n".join(lines),
        kb.topics_list_keyboard(items, can_create),
    )
    return True


async def _render_card(
    callback: types.CallbackQuery,
    state: FSMContext,
    topic_id: int,
) -> bool:
    await state.clear()
    context = await _access_callback(callback)
    if context is None:
        return False
    channel = context["channel"]
    async with session_factory() as session:
        topic = await repos.get_custom_topic(session, topic_id)
        if topic is None or topic.channel_id != channel.id:
            await session.commit()
            await callback.answer(
                "Тема не найдена или принадлежит другому каналу",
                show_alert=True,
            )
            await _render_topics_list(callback, state)
            return False
        metrics = await repos.get_custom_topic_quality_metrics(
            session,
            topic.id,
            channel.id,
        )
        rubrics = await repos.list_custom_topic_topics(session, topic.id)
        await session.commit()

    rubric_names = [rubric.name_ru for rubric in rubrics]
    last_match = _last_match_label(
        metrics.get("last_match_at"),
        context.get("timezone"),
    )
    quality = (
        f"{menu_ui.format_bullet('Совпадений', str(metrics['matches']))}\n"
        f"{menu_ui.format_bullet('Отмечено неверными', str(metrics['irrelevant']))}\n"
        f"{menu_ui.format_bullet('Последнее совпадение', last_match)}\n"
        f"{menu_ui.format_bullet('Доставлено постов (примерно)', str(metrics['delivered']))}"
    )
    if not any(
        (
            metrics["matches"],
            metrics["irrelevant"],
            metrics["delivered"],
        )
    ) and metrics.get("last_match_at") is None:
        quality = "нет данных"

    lines = [
        f"🗂 <b>Тема «{html.escape(topic.name)}»</b>"
        f"{_template_badge(topic)}",
        _channel_hint(context),
        "",
        f"{menu_ui.format_bullet('Область', _scope_label(topic.scope_mode, rubric_names))}",
        f"{menu_ui.format_bullet('Строгость', STRICTNESS_LABELS.get(topic.strictness, topic.strictness))}",
        f"{menu_ui.format_bullet('Статус', STATUS_LABELS.get(topic.status, topic.status))}",
        f"{menu_ui.format_bullet('Версия', str(topic.version))}",
        "",
        f"<b>Описание</b>\n{html.escape(topic.description)}",
        "",
        "<blockquote>📈 <b>Качество</b>\n" + quality + "</blockquote>",
    ]
    if topic.status == "paused":
        lines.extend(
            [
                "",
                "<blockquote>⏸ Тема на паузе и не участвует в роутинге. "
                "Новые события по ней не маршрутизируются; уже размеченные "
                "совпадения и фидбек сохраняются.</blockquote>",
            ]
        )
    await _edit(
        callback,
        "\n".join(lines),
        kb.topic_card_keyboard(topic),
    )
    return True


def _wizard_intro(mode: str, context: dict, data: dict) -> str:
    title = "Новая тема" if mode == "create" else "Редактирование темы"
    lines = [f"🗂 <b>{title}</b>", _channel_hint(context)]
    if mode == "edit" and data.get("name"):
        lines.append(
            menu_ui.format_hint(
                "Текущее название: " + html.escape(str(data["name"]))
            )
        )
    return "\n".join(lines)


def _name_text(context: dict, data: dict) -> str:
    return (
        _wizard_intro(data.get("mode", "create"), context, data)
        + "\n\n<b>Шаг 1 из 7.</b> Название темы\n"
        "Коротко, для списка. Например: «Технологии и ИИ».\n\n"
        + menu_ui.format_hint("Пришлите название одним сообщением.")
    )


def _description_text(context: dict, data: dict) -> str:
    lines = [
        _wizard_intro(data.get("mode", "create"), context, data),
        "",
        "<b>Шаг 2 из 7.</b> Описание темы",
        "Опишите своими словами, о чём события и что считать важным.",
        f"Минимум {TOPIC_DESCRIPTION_MIN} символов — иначе тема слишком общая.",
    ]
    if data.get("description"):
        lines.extend(
            [
                "",
                menu_ui.format_hint("Текущее описание:"),
                f"<blockquote>{html.escape(data['description'])}</blockquote>",
            ]
        )
    return "\n".join(lines)


def _scope_text(context: dict, data: dict) -> str:
    return (
        _wizard_intro(data.get("mode", "create"), context, data)
        + "\n\n<b>Шаг 3 из 7.</b> Область темы\n"
        "Откуда брать события для этой темы?\n\n"
        "• <b>Все источники (ALL)</b> — проверять все события.\n"
        "• <b>Только рубрики (broad)</b> — сначала оставить события, "
        "у которых есть выбранные рубрики.\n\n"
        "<blockquote>⚠️ Для Telegram-источников broad работает только "
        "через наследование меток от сайтов.</blockquote>"
    )


def _broad_topics_text(
    context: dict,
    data: dict,
    topics: list,
) -> str:
    selected = set(int(value) for value in data.get("broad_topic_ids") or [])
    chosen = ", ".join(
        html.escape(topic.name_ru)
        for topic in topics
        if topic.id in selected
    )
    return (
        _wizard_intro(data.get("mode", "create"), context, data)
        + "\n\n<b>Шаг 3 из 7.</b> Рубрики broad\n"
        "Выберите одну или несколько broad-рубрик. Событие попадёт в превью, "
        "только если у него есть хотя бы одна из них.\n\n"
        "<blockquote>⚠️ Для Telegram-источников broad работает только "
        "через наследование меток от сайтов.</blockquote>\n\n"
        + menu_ui.format_bullet(
            "Выбрано",
            chosen or "пока ничего",
        )
    )


def _keywords_line(values: list[str] | None) -> str:
    if not values:
        return "не заданы"
    return ", ".join(html.escape(value) for value in values)


def _keywords_text(context: dict, data: dict) -> str:
    return (
        _wizard_intro(data.get("mode", "create"), context, data)
        + "\n\n<b>Шаг 4 из 7.</b> Ключи темы\n"
        "Профиль ключей по описанию. Его можно изменить вручную.\n\n"
        "<blockquote>"
        f"{menu_ui.format_bullet('Включить', _keywords_line(data.get('include_keywords')))}\n"
        f"{menu_ui.format_bullet('Синонимы', _keywords_line(data.get('synonyms')))}\n"
        f"{menu_ui.format_bullet('Исключить', _keywords_line(data.get('exclude_keywords')))}\n"
        "</blockquote>"
    )


def _manual_keywords_text(context: dict, data: dict, failed: bool) -> str:
    intro = _wizard_intro(data.get("mode", "create"), context, data)
    if failed:
        intro += (
            "\n\n⚠️ Не удалось получить ключи от ИИ. "
            "Введите их вручную."
        )
    return (
        intro
        + "\n\n<b>Ключи темы</b>\n"
        "Пришлите ключи в формате:\n"
        "<blockquote>включить: ставка, ЦБ, ключевая ставка\n"
        "синонимы: регулятор, Банк России\n"
        "исключить: спорт, погода</blockquote>\n"
        "Можно указать только нужные строки. Слова разделяйте запятыми."
    )


def _strictness_text(context: dict, data: dict) -> str:
    current = data.get("strictness") or "norm"
    labels = [
        ("wider", "Шире — больше событий, включая слабые смысловые совпадения."),
        ("norm", "Норм — баланс точности и полноты (по умолчанию)."),
        ("narrower", "Уже — только точные и уверенные совпадения."),
    ]
    body = "\n".join(
        f"{'✅ ' if value == current else '• '}{text}"
        for value, text in labels
    )
    return (
        _wizard_intro(data.get("mode", "create"), context, data)
        + "\n\n<b>Шаг 5 из 7.</b> Строгость\n"
        f"{body}"
    )


def _preview_header(context: dict, data: dict) -> str:
    scope = "ALL" if data.get("scope_mode") == "all" else "broad"
    strictness = STRICTNESS_LABELS.get(
        data.get("strictness") or "norm",
        "норм",
    )
    hint = f"область: {scope} · строгость: {strictness}"
    return (
        f"👀 <b>Превью темы «{html.escape(data.get('name') or '')}»</b>\n"
        f"{_channel_hint(context)}\n"
        f"{menu_ui.format_hint(hint)}"
    )


def _preview_reason(item: dict) -> str:
    if item.get("relevance") == "exact":
        return "точное совпадение"
    if item.get("confidence") == "high":
        return "по смыслу"
    return "слабое"


def _preview_item_block(index: int, item: dict) -> str:
    terms = ", ".join(
        html.escape(term) for term in item.get("matched_terms") or []
    )
    reason = html.escape(item.get("reason") or "")
    details = _preview_reason(item)
    if terms:
        details += f" · ключи: {terms}"
    if reason:
        details += f"\n{reason}"
    return (
        f"<blockquote><b>{index}. {html.escape(item['title'])}</b>\n"
        f"{details}</blockquote>"
    )


def _preview_chunks(context: dict, data: dict, items: list[dict]) -> list[str]:
    header = _preview_header(context, data)
    chunks: list[str] = []
    current = header
    for index, item in enumerate(items, start=1):
        block = _preview_item_block(index, item)
        if current and len(current) + len(block) + 2 > PREVIEW_CHUNK_CHARS:
            chunks.append(current)
            current = ""
        current += ("\n\n" if current else "") + block
    if current:
        chunks.append(current)
    return chunks


def _preview_control_text(data: dict, items: list[dict]) -> str:
    count = len(items)
    pending = len(data.get("pending_feedback") or [])
    if count == 0:
        lines = [
            "👀 <b>Превью темы</b>",
            f"<b>0 из {TOPIC_PREVIEW_LIMIT}</b>",
            "",
            "Подходящих событий пока нет.",
            "",
            menu_ui.format_hint(
                "Можно расширить описание или область, снизить строгость "
                "или подождать новых новостей."
            ),
        ]
    else:
        lines = [
            "📊 <b>Итог превью</b>",
            f"Показано <b>{count} из {TOPIC_PREVIEW_LIMIT}</b>.",
        ]
        if count < TOPIC_PREVIEW_LIMIT:
            lines.append(
                menu_ui.format_hint(
                    "Можно расширить описание или подождать новых событий."
                )
            )
    if pending:
        pending_note = (
            "Фидбек сохраняется вместе с темой."
            if data.get("mode") == "create"
            else "Фидбек сохранён."
        )
        lines.append(
            menu_ui.format_hint(
                f"🚩 Отмечено неверными: {pending}. {pending_note}"
            )
        )
    return "\n".join(lines)


async def _send_preview_control(
    message,
    data: dict,
    items: list[dict],
) -> None:
    await message.answer(
        _preview_control_text(data, items),
        reply_markup=kb.preview_keyboard(data.get("mode", "create")),
        parse_mode="HTML",
    )


async def _send_preview(
    callback: types.CallbackQuery,
    state: FSMContext,
    context: dict,
) -> None:
    data = await state.get_data()
    items = data.get("preview_items") or []
    mode = data.get("mode", "create")
    if not items:
        await _edit(
            callback,
            _preview_control_text(data, items),
            kb.preview_keyboard(mode),
        )
        return
    chunks = _preview_chunks(context, data, items)
    await _edit(callback, chunks[0])
    for chunk in chunks[1:]:
        await callback.message.answer(chunk, parse_mode="HTML")
    await _send_preview_control(callback.message, data, items)


def _preview_topic(data: dict) -> SimpleNamespace:
    return SimpleNamespace(
        id=int(data.get("topic_id") or 0),
        status="active",
        version=1,
        name=data.get("name") or "",
        description=data.get("description") or "",
        scope_mode=data.get("scope_mode") or "all",
        include_keywords=data.get("include_keywords") or [],
        synonyms=data.get("synonyms") or [],
        exclude_keywords=data.get("exclude_keywords") or [],
        strictness=data.get("strictness") or "norm",
    )


async def _run_preview(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    access = await _state_context(
        state,
        callback.from_user,
        callback.message.chat.id,
    )
    if access is None:
        await callback.answer("Сценарий устарел", show_alert=True)
        return
    data, context = access
    mode = data.get("mode", "create")
    await callback.answer("Проверяю события…")
    await safe_edit_text(
        callback.message,
        "🔎 <b>Проверяю последние события…</b>\n"
        + menu_ui.format_hint("Обычно это занимает несколько секунд."),
        parse_mode="HTML",
    )
    topic = _preview_topic(data)
    try:
        async with session_factory() as session:
            history = await repos.list_recent_event_history(
                session,
                days=14,
                limit=300,
            )
            event_topics = await repos.get_grouped_news_topics_bulk(
                session,
                [row.grouped_news_id for row in history],
            )
            await session.commit()

        broad_ids = {
            int(value) for value in data.get("broad_topic_ids") or []
        }
        selected: list[SimpleNamespace] = []
        for row in history:
            labels = event_topics.get(row.grouped_news_id, set())
            if data.get("scope_mode") == "broad" and not (labels & broad_ids):
                continue
            # event_history does not keep the full source list of a group;
            # source visibility is applied later during generation.
            selected.append(
                SimpleNamespace(
                    id=row.grouped_news_id,
                    title=row.title,
                )
            )
        snippets_by_event = {
            row.grouped_news_id: ([row.snippet] if row.snippet else [])
            for row in history
        }
        candidates = select_candidates(
            selected,
            [topic],
            snippets_by_event,
            limit=TOPIC_PREVIEW_LIMIT,
            allowed_pairs={(event.id, topic.id) for event in selected},
        )
        if candidates:
            candidate_ids = {
                candidate.event_id for candidate in candidates
            }
            candidate_pairs = {
                (candidate.event_id, candidate.topic_id)
                for candidate in candidates
            }
            matches = await verify_candidates(
                build_grouper_client(),
                [topic],
                [
                    event
                    for event in selected
                    if event.id in candidate_ids
                ],
                snippets_by_event,
                candidate_pairs,
            )
            passed = filter_by_strictness(
                matches,
                {topic.id: topic},
            )
        else:
            passed = []
    except Exception:
        logger.exception(
            "Не удалось построить превью кастомной темы channel=%s",
            data.get("channel_id"),
        )
        await safe_edit_text(
            callback.message,
            "⚠️ <b>Не удалось проверить события через ИИ</b>\n\n"
            + menu_ui.format_hint(
                "Попробуйте ещё раз. Тема пока не сохранена."
            ),
            reply_markup=kb.preview_error_keyboard(mode),
            parse_mode="HTML",
        )
        return

    titles = {event.id: event.title for event in selected}
    matches_by_event = {
        match.grouped_news_id: match for match in passed
    }
    items: list[dict] = []
    for candidate in candidates:
        match = matches_by_event.get(candidate.event_id)
        if match is None:
            continue
        items.append(
            {
                "grouped_news_id": candidate.event_id,
                "title": titles.get(candidate.event_id, ""),
                "relevance": match.relevance,
                "confidence": match.confidence,
                "reason": match.reason,
                "matched_terms": list(candidate.matched_terms),
            }
        )
    await state.update_data(preview_items=items)
    await state.set_state(CustomTopicStates.preview)
    await _send_preview(callback, state, context)


async def _show_scope(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> bool:
    data, context = await _state_context(
        state,
        callback.from_user,
        callback.message.chat.id,
    ) or (None, None)
    if data is None:
        await callback.answer("Сценарий устарел", show_alert=True)
        return False
    data["mode"] = data.get("mode", "create")
    await state.set_state(CustomTopicStates.choosing_scope)
    await _edit(
        callback,
        _scope_text(context, data),
        kb.scope_keyboard(),
    )
    return True


async def _show_broad_topics(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> bool:
    data, context = await _state_context(
        state,
        callback.from_user,
        callback.message.chat.id,
    ) or (None, None)
    if data is None:
        await callback.answer("Сценарий устарел", show_alert=True)
        return False
    async with session_factory() as session:
        topics = await repos.list_broad_topics(session)
        await session.commit()
    selected = {int(value) for value in data.get("broad_topic_ids") or []}
    await state.set_state(CustomTopicStates.choosing_broad_topics)
    await _edit(
        callback,
        _broad_topics_text(context, data, topics),
        kb.broad_topics_keyboard(topics, selected),
    )
    return True


async def _show_keys(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> bool:
    data, context = await _state_context(
        state,
        callback.from_user,
        callback.message.chat.id,
    ) or (None, None)
    if data is None:
        await callback.answer("Сценарий устарел", show_alert=True)
        return False
    await state.set_state(CustomTopicStates.choosing_keywords)
    await _edit(
        callback,
        _keywords_text(context, data),
        kb.keywords_keyboard(),
    )
    return True


async def _show_strictness(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> bool:
    data, context = await _state_context(
        state,
        callback.from_user,
        callback.message.chat.id,
    ) or (None, None)
    if data is None:
        await callback.answer("Сценарий устарел", show_alert=True)
        return False
    await state.set_state(CustomTopicStates.choosing_strictness)
    await _edit(
        callback,
        _strictness_text(context, data),
        kb.strictness_keyboard(data.get("strictness") or "norm"),
    )
    return True


async def _generate_keys(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    data, context = await _state_context(
        state,
        callback.from_user,
        callback.message.chat.id,
    ) or (None, None)
    if data is None:
        await callback.answer("Сценарий устарел", show_alert=True)
        return
    await callback.answer("Подбираю ключи…")
    await safe_edit_text(
        callback.message,
        "🧠 <b>Подбираю ключи по описанию…</b>\n"
        + menu_ui.format_hint("Обычно это занимает несколько секунд."),
        parse_mode="HTML",
    )
    try:
        profile = await generate_topic_keywords(
            build_generator_client(),
            data.get("name") or "",
            data.get("description") or "",
            channel_id=data.get("channel_id"),
        )
    except Exception:
        logger.exception(
            "Не удалось сгенерировать ключи темы channel=%s",
            data.get("channel_id"),
        )
        await state.set_state(CustomTopicStates.waiting_keywords_edit)
        await _edit(
            callback,
            _manual_keywords_text(context, data, failed=True),
            kb.keywords_edit_keyboard(),
        )
        return
    await state.update_data(**profile_to_data(profile))
    data.update(profile_to_data(profile))
    await state.set_state(CustomTopicStates.choosing_keywords)
    await _edit(
        callback,
        _keywords_text(context, data),
        kb.keywords_keyboard(),
    )


async def _save_topic(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    if data.get("mode") not in ("create", "edit"):
        await callback.answer(
            "Сохранение доступно только из мастера темы",
            show_alert=True,
        )
        return
    context = await _access_callback(callback)
    if context is None:
        return
    if context["channel"].id != data.get("channel_id"):
        await callback.answer(
            "Текущий канал изменился. Откройте темы заново.",
            show_alert=True,
        )
        return
    fields = {
        "name": data.get("name") or "",
        "description": data.get("description") or "",
        "scope_mode": data.get("scope_mode") or "all",
        "include_keywords": data.get("include_keywords") or [],
        "synonyms": data.get("synonyms") or [],
        "exclude_keywords": data.get("exclude_keywords") or [],
        "strictness": data.get("strictness") or "norm",
    }
    topic_id = data.get("topic_id")
    pending_feedback = [
        int(value) for value in data.get("pending_feedback") or []
    ]
    try:
        async with session_factory() as session:
            if data.get("mode") == "edit" and topic_id:
                topic = await repos.update_custom_topic(
                    session,
                    int(topic_id),
                    **fields,
                )
                if topic is None:
                    await session.rollback()
                    await callback.answer(
                        "Тема уже удалена",
                        show_alert=True,
                    )
                    await _render_topics_list(callback, state)
                    return
                saved_id = topic.id
            else:
                saved_id = await repos.create_custom_topic(
                    session,
                    channel_id=context["channel"].id,
                    created_by_client_id=context["client_id"],
                    status="active",
                    **fields,
                )
            broad_ids = (
                [
                    int(value)
                    for value in data.get("broad_topic_ids") or []
                ]
                if fields["scope_mode"] == "broad"
                else []
            )
            await repos.set_custom_topic_topics(
                session,
                saved_id,
                broad_ids,
                bump_version=False,
            )
            for grouped_news_id in pending_feedback:
                await repos.add_custom_topic_feedback(
                    session,
                    custom_topic_id=saved_id,
                    client_id=context["client_id"],
                    grouped_news_id=grouped_news_id,
                )
            await session.commit()
    except CustomTopicLimitExceeded:
        await callback.answer(
            f"Лимит своих тем: {repos.CUSTOM_TOPICS_LIMIT}. "
            "Удалите одну из своих тем, чтобы создать новую. "
            "Шаблоны добавляются отдельно и в лимит не входят.",
            show_alert=True,
        )
        return
    await callback.answer("Тема сохранена")
    await _render_card(callback, state, saved_id)


def _feedback_prompt_text(data: dict) -> str:
    total = len(data.get("preview_items") or [])
    return (
        "🚩 <b>Отметьте неверные события</b>\n\n"
        f"В превью {total} событий. Пришлите их номера через запятую, "
        "например: <code>1, 3, 6</code>.\n\n"
        + menu_ui.format_hint(
            "Фидбек сохраняется отдельно. Автопауза и правка темы "
            "по фидбеку не выполняются."
        )
    )


def _feedback_saved_text(data: dict, count: int) -> str:
    if data.get("mode") == "create":
        return (
            f"🚩 Отмечено неверными: {count}. "
            "Запишу фидбек при сохранении темы."
        )
    return (
        f"🚩 Отмечено неверными: {count}. Фидбек сохранён."
    )


def _parse_feedback_numbers(raw: str, total: int) -> list[int]:
    parts = [part for part in re.split(r"[,\s]+", raw.strip()) if part]
    if not parts:
        raise ValueError("empty")
    numbers: list[int] = []
    for part in parts:
        try:
            number = int(part)
        except ValueError as exc:
            raise ValueError("not a number") from exc
        if number < 1 or number > total:
            raise ValueError("out of range")
        if number not in numbers:
            numbers.append(number)
    return numbers


# ---------------------------------------------------------------------------
# Navigation
# ---------------------------------------------------------------------------


@router.callback_query(F.data == menu_ui.MENU_MY_TOPICS)
async def open_topics(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    if await _render_topics_list(callback, state):
        await callback.answer()


@router.callback_query(F.data == kb.TOPICS_LIST)
async def topics_list(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    if await _render_topics_list(callback, state):
        await callback.answer()


async def _creation_state(
    channel_id: int,
) -> tuple[list, list, list, str | None]:
    async with session_factory() as session:
        topics = await repos.list_custom_topics(session, channel_id)
        await session.commit()
    templates, template_error = await _load_templates_safely()
    added_codes = {
        topic.template_code
        for topic in topics
        if topic.template_code is not None
    }
    available = [
        template
        for template in templates
        if template.code not in added_codes
    ]
    return topics, templates, available, template_error


@router.callback_query(F.data == kb.TOPIC_CREATE)
async def create_topic(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    context = await _access_callback(callback)
    if context is None:
        return
    topics, templates, available, template_error = await _creation_state(
        context["channel"].id,
    )
    own_count = _own_topics_count(topics)
    can_own = own_count < repos.CUSTOM_TOPICS_LIMIT
    can_template = bool(available)
    if not can_own and not can_template:
        message = (
            "Лимит своих тем исчерпан, шаблоны временно недоступны."
            if template_error
            else "Все шаблоны добавлены, лимит своих тем исчерпан."
        )
        await callback.answer(message, show_alert=True)
        return
    await state.clear()
    lines = [
        "🧩 <b>Создать тему</b>",
        _channel_hint(context),
        "",
        "<b>Как создать тему?</b>",
        "• <b>Из шаблона</b> — готовый профиль, добавляется сразу, "
        "без обращения к ИИ.",
        "• <b>Своя с нуля</b> — мастер с описанием, ключами и превью.",
    ]
    if template_error:
        lines.extend(
            [
                "",
                menu_ui.format_hint(
                    "Шаблоны тем временно недоступны: "
                    f"{html.escape(template_error)}"
                ),
            ]
        )
    elif templates and not available:
        lines.extend(
            [
                "",
                menu_ui.format_hint("Все шаблоны уже добавлены."),
            ]
        )
    await _edit(
        callback,
        "\n".join(lines),
        kb.topic_create_choice_keyboard(
            can_template=can_template,
            can_own=can_own,
        ),
    )
    await callback.answer()


@router.callback_query(F.data == kb.TOPIC_CREATE_OWN)
async def create_topic_own(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    context = await _access_callback(callback)
    if context is None:
        return
    topics, _templates, _available, _error = await _creation_state(
        context["channel"].id,
    )
    if _own_topics_count(topics) >= repos.CUSTOM_TOPICS_LIMIT:
        await callback.answer(
            f"Лимит своих тем: {repos.CUSTOM_TOPICS_LIMIT}. "
            "Удалите одну из своих тем, чтобы создать новую. "
            "Шаблоны добавляются отдельно и в лимит не входят.",
            show_alert=True,
        )
        return
    await state.clear()
    await state.set_state(CustomTopicStates.waiting_name)
    await state.update_data(
        mode="create",
        channel_id=context["channel"].id,
        client_id=context["client_id"],
        broad_topic_ids=[],
        strictness="norm",
    )
    await _edit(
        callback,
        _name_text(context, {"mode": "create"}),
        kb.cancel_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data == kb.TOPIC_CREATE_TEMPLATE)
async def create_topic_template(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    context = await _access_callback(callback)
    if context is None:
        return
    topics, templates, available, template_error = await _creation_state(
        context["channel"].id,
    )
    if template_error:
        await callback.answer(
            f"Шаблоны тем недоступны: {template_error}",
            show_alert=True,
        )
        return
    if not templates:
        await callback.answer("Шаблоны тем не найдены.", show_alert=True)
        return
    await state.clear()
    added_codes = {
        topic.template_code
        for topic in topics
        if topic.template_code is not None
    }
    lines = [
        "🧩 <b>Темы из шаблонов</b>",
        _channel_hint(context),
        "",
        menu_ui.format_hint(
            "Готовые профили добавляются одной кнопкой. "
            "ИИ при добавлении не вызывается."
        ),
    ]
    template_lines = []
    for index, template in enumerate(templates, start=1):
        marker = " ✅ добавлена" if template.code in added_codes else ""
        template_lines.append(
            f"{index}. <b>{html.escape(template.title)}</b>{marker}\n"
            f"{html.escape(_template_short_description(template.description))}"
        )
    lines.extend(["", "<blockquote>" + "\n\n".join(template_lines) + "</blockquote>"])
    if not available:
        lines.extend(
            [
                "",
                menu_ui.format_hint("Все шаблоны уже добавлены."),
            ]
        )
    await _edit(
        callback,
        "\n".join(lines),
        kb.topic_templates_keyboard(templates, added_codes),
    )
    await callback.answer()


@router.callback_query(F.data == kb.TOPIC_TEMPLATE_ADDED)
async def template_already_added(
    callback: types.CallbackQuery,
) -> None:
    await callback.answer("Этот шаблон уже добавлен", show_alert=True)


@router.callback_query(F.data.startswith(kb.TOPIC_TEMPLATE_ADD_PREFIX))
async def add_topic_template(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    template_code = callback.data.rsplit(":", 1)[-1]
    context = await _access_callback(callback)
    if context is None:
        return
    try:
        templates = load_topic_templates()
    except TopicTemplateError as exc:
        await callback.answer(
            f"Шаблоны тем недоступны: {exc}",
            show_alert=True,
        )
        return
    template = next(
        (item for item in templates if item.code == template_code),
        None,
    )
    if template is None:
        await callback.answer(
            "Шаблон не найден или больше неактивен.",
            show_alert=True,
        )
        return
    try:
        async with session_factory() as session:
            topics = await repos.list_custom_topics(
                session,
                context["channel"].id,
            )
            if any(
                topic.template_code == template.code
                for topic in topics
            ):
                await session.rollback()
                await callback.answer(
                    "Этот шаблон уже добавлен",
                    show_alert=True,
                )
                return
            broad_topic_ids: list[int] = []
            if template.scope_mode == "broad":
                for broad_code in template.broad_topics:
                    broad_topic = await repos.get_topic_by_code(
                        session,
                        broad_code,
                    )
                    if broad_topic is None:
                        raise ValueError(
                            f"В шаблоне указана неизвестная рубрика: "
                            f"{broad_code}"
                        )
                    broad_topic_ids.append(broad_topic.id)
            saved_id = await repos.create_custom_topic(
                session,
                channel_id=context["channel"].id,
                created_by_client_id=context["client_id"],
                name=template.title,
                description=template.description,
                scope_mode=template.scope_mode,
                include_keywords=list(template.include_keywords),
                synonyms=list(template.synonyms),
                exclude_keywords=list(template.exclude_keywords),
                strictness=template.strictness,
                status="active",
                template_code=template.code,
            )
            if broad_topic_ids:
                await repos.set_custom_topic_topics(
                    session,
                    saved_id,
                    broad_topic_ids,
                    bump_version=False,
                )
            await session.commit()
    except CustomTopicTemplateExists:
        await callback.answer(
            "Этот шаблон уже добавлен",
            show_alert=True,
        )
        return
    except (ValueError, TopicTemplateError) as exc:
        await callback.answer(str(exc), show_alert=True)
        return
    await callback.answer("Тема добавлена")
    await _render_card(callback, state, saved_id)


@router.callback_query(F.data.startswith(kb.TOPIC_OPEN_PREFIX))
async def open_topic(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    topic_id = callback_int(callback.data, 2)
    if topic_id is None:
        await callback.answer("Некорректная кнопка", show_alert=True)
        return
    if await _render_card(callback, state, topic_id):
        await callback.answer()


@router.callback_query(F.data.startswith(kb.TOPIC_EDIT_PREFIX))
async def edit_topic(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    topic_id = callback_int(callback.data, 2)
    context = await _access_callback(callback)
    if topic_id is None or context is None:
        return
    async with session_factory() as session:
        topic = await repos.get_custom_topic(session, topic_id)
        if topic is None or topic.channel_id != context["channel"].id:
            await session.commit()
            await callback.answer("Тема не найдена", show_alert=True)
            return
        broad_map = await repos.get_custom_topic_topic_ids(
            session,
            [topic.id],
        )
        await session.commit()
    await state.clear()
    await state.set_state(CustomTopicStates.waiting_name)
    await state.update_data(
        mode="edit",
        topic_id=topic.id,
        channel_id=context["channel"].id,
        client_id=context["client_id"],
        name=topic.name,
        description=topic.description,
        scope_mode=topic.scope_mode,
        broad_topic_ids=sorted(broad_map.get(topic.id, set())),
        include_keywords=topic.include_keywords or [],
        synonyms=topic.synonyms or [],
        exclude_keywords=topic.exclude_keywords or [],
        strictness=topic.strictness,
        pending_feedback=[],
    )
    await _edit(
        callback,
        _name_text(
            context,
            {
                "mode": "edit",
                "name": topic.name,
            },
        ),
        kb.cancel_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data == kb.TOPIC_CANCEL)
async def cancel_wizard(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    if await _render_topics_list(callback, state):
        await callback.answer("Сценарий отменён")


# ---------------------------------------------------------------------------
# Wizard text steps
# ---------------------------------------------------------------------------


@router.message(
    StateFilter(CustomTopicStates.waiting_name),
    F.text,
    ~F.text.startswith("/"),
)
async def receive_name(
    message: types.Message,
    state: FSMContext,
) -> None:
    access = await _state_context(
        state,
        message.from_user,
        message.chat.id,
    )
    if access is None:
        await state.clear()
        await message.answer("Сценарий устарел. Откройте «Мои темы» заново.")
        return
    data, context = access
    name = (message.text or "").strip()
    if not name:
        await message.answer(
            "Название не может быть пустым. Пришлите короткое название.",
            reply_markup=kb.cancel_keyboard(),
        )
        return
    if len(name) > 255:
        await message.answer(
            "Слишком длинное название: максимум 255 символов.",
            reply_markup=kb.cancel_keyboard(),
        )
        return
    await state.update_data(name=name)
    data["name"] = name
    await state.set_state(CustomTopicStates.waiting_description)
    await message.answer(
        _description_text(context, data),
        reply_markup=kb.cancel_keyboard(),
        parse_mode="HTML",
    )


@router.message(
    StateFilter(CustomTopicStates.waiting_description),
    F.text,
    ~F.text.startswith("/"),
)
async def receive_description(
    message: types.Message,
    state: FSMContext,
) -> None:
    access = await _state_context(
        state,
        message.from_user,
        message.chat.id,
    )
    if access is None:
        await state.clear()
        await message.answer("Сценарий устарел. Откройте «Мои темы» заново.")
        return
    data, context = access
    description = (message.text or "").strip()
    if len(description) < TOPIC_DESCRIPTION_MIN:
        await message.answer(
            "Описание слишком общо, опишите конкретнее: "
            f"минимум {TOPIC_DESCRIPTION_MIN} символов "
            f"(сейчас {len(description)}).",
            reply_markup=kb.cancel_keyboard(),
        )
        return
    await state.update_data(description=description)
    data["description"] = description
    await state.set_state(CustomTopicStates.choosing_scope)
    await message.answer(
        _scope_text(context, data),
        reply_markup=kb.scope_keyboard(),
        parse_mode="HTML",
    )


@router.message(
    StateFilter(CustomTopicStates.waiting_keywords_edit),
    F.text,
    ~F.text.startswith("/"),
)
async def receive_keywords(
    message: types.Message,
    state: FSMContext,
) -> None:
    access = await _state_context(
        state,
        message.from_user,
        message.chat.id,
    )
    if access is None:
        await state.clear()
        await message.answer("Сценарий устарел. Откройте «Мои темы» заново.")
        return
    data, context = access
    profile = parse_manual_keywords(message.text or "")
    if not (profile.include_keywords or profile.synonyms):
        await message.answer(
            "Не увидел ни одного ключа. Пришлите хотя бы строку "
            "«включить: слово, слово».",
            reply_markup=kb.keywords_edit_keyboard(),
        )
        return
    updates = profile_to_data(profile)
    await state.update_data(**updates)
    data.update(updates)
    await state.set_state(CustomTopicStates.choosing_keywords)
    await message.answer(
        _keywords_text(context, data),
        reply_markup=kb.keywords_keyboard(),
        parse_mode="HTML",
    )


@router.message(
    StateFilter(CustomTopicStates.waiting_feedback_numbers),
    F.text,
    ~F.text.startswith("/"),
)
async def receive_feedback_numbers(
    message: types.Message,
    state: FSMContext,
) -> None:
    access = await _state_context(
        state,
        message.from_user,
        message.chat.id,
    )
    if access is None:
        await state.clear()
        await message.answer("Сценарий устарел. Откройте «Мои темы» заново.")
        return
    data, context = access
    items = data.get("preview_items") or []
    try:
        numbers = _parse_feedback_numbers(
            message.text or "",
            len(items),
        )
    except ValueError:
        await message.answer(
            "Не понял номера. Пришлите числа от 1 до "
            f"{len(items)} через запятую, например: 1, 3, 6.",
            reply_markup=kb.feedback_keyboard(),
        )
        return

    grouped_ids = [
        int(items[number - 1]["grouped_news_id"]) for number in numbers
    ]
    if data.get("mode") in ("edit", "card") and data.get("topic_id"):
        async with session_factory() as session:
            topic = await repos.get_custom_topic(
                session,
                int(data["topic_id"]),
            )
            if topic is not None and topic.channel_id == context["channel"].id:
                for grouped_news_id in grouped_ids:
                    await repos.add_custom_topic_feedback(
                        session,
                        custom_topic_id=topic.id,
                        client_id=context["client_id"],
                        grouped_news_id=grouped_news_id,
                    )
            await session.commit()
    else:
        # A new topic has no id until the final save, so preview feedback is
        # staged in FSM and written atomically with topic creation.
        pending = {
            int(value) for value in data.get("pending_feedback") or []
        }
        pending.update(grouped_ids)
        await state.update_data(pending_feedback=sorted(pending))
        data["pending_feedback"] = sorted(pending)

    await state.set_state(CustomTopicStates.preview)
    control = _feedback_saved_text(data, len(grouped_ids))
    control += "\n\n" + _preview_control_text(
        data,
        data.get("preview_items") or [],
    )
    await message.answer(
        control,
        reply_markup=kb.preview_keyboard(data.get("mode", "create")),
        parse_mode="HTML",
    )


# ---------------------------------------------------------------------------
# Wizard callbacks
# ---------------------------------------------------------------------------


@router.callback_query(F.data == kb.TOPIC_SCOPE_ALL)
async def choose_scope_all(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    access = await _state_context(
        state,
        callback.from_user,
        callback.message.chat.id,
    )
    if access is None:
        await callback.answer("Сценарий устарел", show_alert=True)
        return
    data, _context_value = access
    await state.update_data(scope_mode="all", broad_topic_ids=[])
    data.update(scope_mode="all", broad_topic_ids=[])
    await _generate_keys(callback, state)


@router.callback_query(F.data == kb.TOPIC_SCOPE_BROAD)
async def choose_scope_broad(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    access = await _state_context(
        state,
        callback.from_user,
        callback.message.chat.id,
    )
    if access is None:
        await callback.answer("Сценарий устарел", show_alert=True)
        return
    await state.update_data(scope_mode="broad")
    if await _show_broad_topics(callback, state):
        await callback.answer()


@router.callback_query(F.data.startswith(kb.TOPIC_BROAD_PREFIX))
async def toggle_broad_topic(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    topic_id = callback_int(callback.data, 2)
    access = await _state_context(
        state,
        callback.from_user,
        callback.message.chat.id,
    )
    if topic_id is None or access is None:
        await callback.answer("Сценарий устарел", show_alert=True)
        return
    data, context = access
    selected = {
        int(value) for value in data.get("broad_topic_ids") or []
    }
    if topic_id in selected:
        selected.remove(topic_id)
    else:
        selected.add(topic_id)
    await state.update_data(broad_topic_ids=sorted(selected))
    data["broad_topic_ids"] = sorted(selected)
    async with session_factory() as session:
        topics = await repos.list_broad_topics(session)
        await session.commit()
    await _edit(
        callback,
        _broad_topics_text(context, data, topics),
        kb.broad_topics_keyboard(topics, selected),
    )
    await callback.answer()


@router.callback_query(F.data == kb.TOPIC_BROAD_DONE)
async def broad_topics_done(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    access = await _state_context(
        state,
        callback.from_user,
        callback.message.chat.id,
    )
    if access is None:
        await callback.answer("Сценарий устарел", show_alert=True)
        return
    data, _context_value = access
    if not data.get("broad_topic_ids"):
        await callback.answer(
            "Выберите хотя бы одну рубрику",
            show_alert=True,
        )
        return
    await _generate_keys(callback, state)


@router.callback_query(F.data == kb.TOPIC_BROAD_BACK)
async def broad_topics_back(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    if await _show_scope(callback, state):
        await callback.answer()


@router.callback_query(F.data == kb.TOPIC_KEYS_EDIT)
async def keywords_edit(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    access = await _state_context(
        state,
        callback.from_user,
        callback.message.chat.id,
    )
    if access is None:
        await callback.answer("Сценарий устарел", show_alert=True)
        return
    data, context = access
    await state.set_state(CustomTopicStates.waiting_keywords_edit)
    await _edit(
        callback,
        _manual_keywords_text(context, data, failed=False),
        kb.keywords_edit_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data == kb.TOPIC_KEYS_SHOW)
async def keywords_show(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    if await _show_keys(callback, state):
        await callback.answer()


@router.callback_query(F.data == kb.TOPIC_KEYS_CONTINUE)
async def keywords_continue(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    if await _show_strictness(callback, state):
        await callback.answer()


@router.callback_query(F.data == kb.TOPIC_KEYS_BACK)
async def keywords_back(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    if await _show_scope(callback, state):
        await callback.answer()


@router.callback_query(F.data.startswith(kb.TOPIC_STRICT_PREFIX))
async def choose_strictness(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    strictness = callback.data.rsplit(":", 1)[-1]
    if strictness not in ("wider", "norm", "narrower"):
        await callback.answer("Некорректная строгость", show_alert=True)
        return
    access = await _state_context(
        state,
        callback.from_user,
        callback.message.chat.id,
    )
    if access is None:
        await callback.answer("Сценарий устарел", show_alert=True)
        return
    await state.update_data(strictness=strictness, preview_items=[])
    await _run_preview(callback, state)


@router.callback_query(F.data == kb.TOPIC_STRICT_BACK)
async def strictness_back(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    if await _show_keys(callback, state):
        await callback.answer()


@router.callback_query(F.data == kb.TOPIC_PREVIEW_RETRY)
async def preview_retry(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    access = await _state_context(
        state,
        callback.from_user,
        callback.message.chat.id,
    )
    if access is None:
        await callback.answer("Сценарий устарел", show_alert=True)
        return
    await _run_preview(callback, state)


@router.callback_query(F.data == kb.TOPIC_PREVIEW_BAD)
async def preview_mark_bad(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    access = await _state_context(
        state,
        callback.from_user,
        callback.message.chat.id,
    )
    if access is None:
        await callback.answer("Сценарий устарел", show_alert=True)
        return
    data, _context_value = access
    if not data.get("preview_items"):
        await callback.answer(
            "В превью нет событий",
            show_alert=True,
        )
        return
    await state.set_state(CustomTopicStates.waiting_feedback_numbers)
    await _edit(
        callback,
        _feedback_prompt_text(data),
        kb.feedback_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data == kb.TOPIC_FEEDBACK_BACK)
async def feedback_back(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    await _refresh_preview_control(callback, state)


async def _refresh_preview_control(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    access = await _state_context(
        state,
        callback.from_user,
        callback.message.chat.id,
    )
    if access is None:
        await callback.answer("Сценарий устарел", show_alert=True)
        return
    data, _context_value = access
    await state.set_state(CustomTopicStates.preview)
    await _edit(
        callback,
        _preview_control_text(
            data,
            data.get("preview_items") or [],
        ),
        kb.preview_keyboard(data.get("mode", "create")),
    )
    await callback.answer()


@router.callback_query(F.data == kb.TOPIC_PREVIEW_BACK)
async def preview_back(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    if data.get("mode") == "card" and data.get("topic_id"):
        if await _render_card(callback, state, int(data["topic_id"])):
            await callback.answer()
        return
    if await _show_strictness(callback, state):
        await callback.answer()


@router.callback_query(F.data == kb.TOPIC_PREVIEW_SAVE)
async def preview_save(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    await _save_topic(callback, state)


# ---------------------------------------------------------------------------
# Card actions
# ---------------------------------------------------------------------------


@router.callback_query(F.data.startswith(kb.TOPIC_PAUSE_PREFIX))
async def toggle_topic_status(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    topic_id = callback_int(callback.data, 2)
    context = await _access_callback(callback)
    if topic_id is None or context is None:
        return
    async with session_factory() as session:
        topic = await repos.get_custom_topic(session, topic_id)
        if topic is None or topic.channel_id != context["channel"].id:
            await session.commit()
            await callback.answer("Тема не найдена", show_alert=True)
            return
        if topic.status == "paused":
            await repos.set_custom_topic_status(session, topic.id, "active")
            message = (
                "▶️ Тема снова активна: роутинг подхватит её "
                "при следующем цикле."
            )
        else:
            await repos.set_custom_topic_status(session, topic.id, "paused")
            message = (
                "⏸ Тема на паузе: новые события не маршрутизируются. "
                "Уже размеченные совпадения и фидбек сохраняются."
            )
        await session.commit()
    await callback.answer(message, show_alert=True)
    await _render_card(callback, state, topic_id)


@router.callback_query(F.data.startswith(kb.TOPIC_DELETE_PREFIX))
async def delete_topic(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    topic_id = callback_int(callback.data, 2)
    context = await _access_callback(callback)
    if topic_id is None or context is None:
        return
    async with session_factory() as session:
        topic = await repos.get_custom_topic(session, topic_id)
        await session.commit()
    if topic is None or topic.channel_id != context["channel"].id:
        await callback.answer("Тема не найдена", show_alert=True)
        return
    await state.clear()
    await state.set_state(CustomTopicStates.confirming_delete)
    await state.update_data(
        topic_id=topic.id,
        channel_id=context["channel"].id,
        client_id=context["client_id"],
    )
    await _edit(
        callback,
        f"🗑 <b>Удалить тему «{html.escape(topic.name)}»?</b>\n\n"
        "Тема, её рубрики и все размеченные совпадения будут удалены. "
        "События этой темы больше не будут маршрутизироваться.",
        kb.delete_confirm_keyboard(topic.id),
    )
    await callback.answer()


@router.callback_query(F.data.startswith(kb.TOPIC_DELETE_CONFIRM_PREFIX))
async def confirm_delete_topic(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    topic_id = callback_int(callback.data, 2)
    context = await _access_callback(callback)
    if topic_id is None or context is None:
        return
    async with session_factory() as session:
        topic = await repos.get_custom_topic(session, topic_id)
        if topic is None or topic.channel_id != context["channel"].id:
            await session.commit()
            await callback.answer("Тема не найдена", show_alert=True)
            return
        await repos.delete_custom_topic(session, topic.id)
        await session.commit()
    await callback.answer(
        "Тема удалена: её события больше не маршрутизируются.",
        show_alert=True,
    )
    await _render_topics_list(callback, state)


@router.callback_query(F.data.startswith(kb.TOPIC_DELETE_CANCEL_PREFIX))
async def cancel_delete_topic(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    topic_id = callback_int(callback.data, 2)
    if topic_id is None:
        await callback.answer("Некорректная кнопка", show_alert=True)
        return
    if await _render_card(callback, state, topic_id):
        await callback.answer("Тема не удалена")


@router.callback_query(F.data.startswith(kb.TOPIC_CARD_PREVIEW_PREFIX))
async def repeat_preview(
    callback: types.CallbackQuery,
    state: FSMContext,
) -> None:
    topic_id = callback_int(callback.data, 2)
    context = await _access_callback(callback)
    if topic_id is None or context is None:
        return
    async with session_factory() as session:
        topic = await repos.get_custom_topic(session, topic_id)
        if topic is None or topic.channel_id != context["channel"].id:
            await session.commit()
            await callback.answer("Тема не найдена", show_alert=True)
            return
        broad_map = await repos.get_custom_topic_topic_ids(
            session,
            [topic.id],
        )
        await session.commit()
    await state.clear()
    await state.set_state(CustomTopicStates.preview)
    await state.update_data(
        mode="card",
        topic_id=topic.id,
        channel_id=context["channel"].id,
        client_id=context["client_id"],
        name=topic.name,
        description=topic.description,
        scope_mode=topic.scope_mode,
        broad_topic_ids=sorted(broad_map.get(topic.id, set())),
        include_keywords=topic.include_keywords or [],
        synonyms=topic.synonyms or [],
        exclude_keywords=topic.exclude_keywords or [],
        strictness=topic.strictness,
        pending_feedback=[],
    )
    await _run_preview(callback, state)


__all__ = ["router"]
