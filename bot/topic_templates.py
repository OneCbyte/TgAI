"""Ready-made custom topic templates loaded from YAML."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TEMPLATES_PATH = PROJECT_ROOT / "data" / "topic_templates.yaml"

DESCRIPTION_MIN_WORDS = 150
DESCRIPTION_MAX_WORDS = 200
CODE_RE = re.compile(r"^[a-z][a-z0-9_]*$")
SCOPE_VALUES = frozenset({"all", "broad"})
STRICTNESS_VALUES = frozenset({"wider", "norm", "narrower"})


class TopicTemplateError(ValueError):
    """The templates file is missing or contains an invalid template."""


@dataclass(frozen=True)
class TopicTemplate:
    code: str
    title: str
    description: str
    scope_mode: str
    broad_topics: tuple[str, ...]
    include_keywords: tuple[str, ...]
    synonyms: tuple[str, ...]
    exclude_keywords: tuple[str, ...]
    strictness: str
    sort_order: int
    is_active: bool = True


def _string_list(
    value: Any,
    field: str,
    code: str,
) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise TopicTemplateError(
            f"Шаблон {code}: поле {field} должно быть списком."
        )
    result: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise TopicTemplateError(
                f"Шаблон {code}: поле {field} должно содержать строки."
            )
        text = item.strip()
        if text not in result:
            result.append(text)
    return tuple(result)


def _parse_template(raw: Any, index: int) -> TopicTemplate:
    if not isinstance(raw, dict):
        raise TopicTemplateError(
            f"Шаблон #{index + 1}: ожидается объект YAML."
        )

    required = (
        "code",
        "title",
        "description",
        "scope_mode",
        "broad_topics",
        "include_keywords",
        "synonyms",
        "exclude_keywords",
        "strictness",
        "sort_order",
    )
    missing = [field for field in required if field not in raw]
    if missing:
        raise TopicTemplateError(
            f"Шаблон #{index + 1}: пропущены поля: {', '.join(missing)}."
        )

    code = raw["code"]
    if not isinstance(code, str) or not CODE_RE.fullmatch(code):
        raise TopicTemplateError(
            f"Шаблон #{index + 1}: code должен быть латиницей "
            "в формате snake_case."
        )

    title = raw["title"]
    if not isinstance(title, str) or not title.strip():
        raise TopicTemplateError(f"Шаблон {code}: title не может быть пустым.")
    title = title.strip()
    if len(title) > 255:
        raise TopicTemplateError(
            f"Шаблон {code}: title длиннее 255 символов."
        )

    description = raw["description"]
    if not isinstance(description, str):
        raise TopicTemplateError(
            f"Шаблон {code}: description должен быть текстом."
        )
    description = description.strip()
    words = len(description.split())
    if not DESCRIPTION_MIN_WORDS <= words <= DESCRIPTION_MAX_WORDS:
        raise TopicTemplateError(
            f"Шаблон {code}: description должен содержать "
            f"{DESCRIPTION_MIN_WORDS}–{DESCRIPTION_MAX_WORDS} слов "
            f"(сейчас {words})."
        )

    scope_mode = raw["scope_mode"]
    if scope_mode not in SCOPE_VALUES:
        raise TopicTemplateError(
            f"Шаблон {code}: scope_mode должен быть all или broad."
        )

    broad_topics = _string_list(raw["broad_topics"], "broad_topics", code)
    if scope_mode == "broad" and not broad_topics:
        raise TopicTemplateError(
            f"Шаблон {code}: для broad нужен хотя бы один broad_topic."
        )
    if scope_mode == "all" and broad_topics:
        raise TopicTemplateError(
            f"Шаблон {code}: для scope_mode=all broad_topics должен быть пустым."
        )

    include_keywords = _string_list(
        raw["include_keywords"],
        "include_keywords",
        code,
    )
    synonyms = _string_list(raw["synonyms"], "synonyms", code)
    exclude_keywords = _string_list(
        raw["exclude_keywords"],
        "exclude_keywords",
        code,
    )
    if not include_keywords and not synonyms:
        raise TopicTemplateError(
            f"Шаблон {code}: нужен хотя бы один include_keyword или synonym."
        )

    strictness = raw["strictness"]
    if strictness not in STRICTNESS_VALUES:
        raise TopicTemplateError(
            f"Шаблон {code}: strictness должен быть wider, norm или narrower."
        )

    sort_order = raw["sort_order"]
    if not isinstance(sort_order, int) or isinstance(sort_order, bool):
        raise TopicTemplateError(
            f"Шаблон {code}: sort_order должен быть целым числом."
        )

    is_active = raw.get("is_active", True)
    if not isinstance(is_active, bool):
        raise TopicTemplateError(
            f"Шаблон {code}: is_active должен быть true или false."
        )

    return TopicTemplate(
        code=code,
        title=title,
        description=description,
        scope_mode=scope_mode,
        broad_topics=broad_topics,
        include_keywords=include_keywords,
        synonyms=synonyms,
        exclude_keywords=exclude_keywords,
        strictness=strictness,
        sort_order=sort_order,
        is_active=is_active,
    )


def load_topic_templates(
    path: Path | None = None,
    *,
    active_only: bool = True,
) -> list[TopicTemplate]:
    """Read and validate templates on every call."""

    template_path = path or DEFAULT_TEMPLATES_PATH
    try:
        raw = yaml.safe_load(template_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise TopicTemplateError(
            f"Файл шаблонов тем не найден: {template_path}."
        ) from exc
    except yaml.YAMLError as exc:
        raise TopicTemplateError(
            f"Не удалось разобрать шаблоны тем: {exc}."
        ) from exc
    except OSError as exc:
        raise TopicTemplateError(
            f"Не удалось прочитать шаблоны тем: {exc}."
        ) from exc

    items = raw.get("templates") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        raise TopicTemplateError(
            "Шаблоны тем должны быть списком или объектом с ключом templates."
        )

    templates = [
        _parse_template(item, index)
        for index, item in enumerate(items)
    ]
    codes = [template.code for template in templates]
    if len(codes) != len(set(codes)):
        raise TopicTemplateError("Шаблоны тем содержат повторяющиеся code.")

    if active_only:
        templates = [template for template in templates if template.is_active]
    return sorted(templates, key=lambda template: (template.sort_order, template.code))


__all__ = [
    "DEFAULT_TEMPLATES_PATH",
    "TopicTemplate",
    "TopicTemplateError",
    "load_topic_templates",
]
