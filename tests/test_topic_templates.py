from pathlib import Path

import pytest
import yaml

from bot.topic_templates import (
    TopicTemplateError,
    load_topic_templates,
)


def _description() -> str:
    return " ".join(["слово"] * 160)


def _template(**overrides) -> dict:
    payload = {
        "code": "test_template",
        "title": "Тестовый шаблон",
        "description": _description(),
        "scope_mode": "all",
        "broad_topics": [],
        "include_keywords": ["ключ"],
        "synonyms": ["синоним"],
        "exclude_keywords": ["стоп"],
        "strictness": "norm",
        "sort_order": 10,
    }
    payload.update(overrides)
    return payload


def _write(path: Path, templates: list[dict]) -> None:
    path.write_text(
        yaml.safe_dump(templates, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )


def test_default_templates_are_sorted_and_complete():
    templates = load_topic_templates()

    assert [template.code for template in templates] == [
        "economy_finance",
        "tech_ai",
        "esports",
        "showbiz_music",
        "life_society",
        "science_space",
        "health",
        "auto_transport",
    ]
    assert all(
        150 <= len(template.description.split()) <= 200
        for template in templates
    )


def test_loader_reads_yaml_on_every_call(tmp_path):
    path = tmp_path / "templates.yaml"
    _write(path, [_template()])

    first = load_topic_templates(path)
    _write(path, [_template(code="second_template", title="Второй")])
    second = load_topic_templates(path)

    assert [template.code for template in first] == ["test_template"]
    assert [template.code for template in second] == ["second_template"]


def test_invalid_yaml_raises_clear_error(tmp_path):
    path = tmp_path / "templates.yaml"
    path.write_text("templates: [", encoding="utf-8")

    with pytest.raises(TopicTemplateError, match="разобрать"):
        load_topic_templates(path)


def test_template_validation_rejects_bad_fields(tmp_path):
    path = tmp_path / "templates.yaml"
    _write(path, [_template(scope_mode="unknown")])

    with pytest.raises(TopicTemplateError, match="scope_mode"):
        load_topic_templates(path)

    _write(path, [_template(description="слишком коротко")])
    with pytest.raises(TopicTemplateError, match="150–200"):
        load_topic_templates(path)

    _write(path, [_template(broad_topics=["science"])])
    with pytest.raises(TopicTemplateError, match="broad_topics"):
        load_topic_templates(path)


def test_inactive_templates_are_filtered(tmp_path):
    path = tmp_path / "templates.yaml"
    _write(
        path,
        [
            _template(code="active_template"),
            _template(code="inactive_template", is_active=False),
        ],
    )

    active = load_topic_templates(path)
    all_templates = load_topic_templates(path, active_only=False)

    assert [template.code for template in active] == ["active_template"]
    assert [template.code for template in all_templates] == [
        "active_template",
        "inactive_template",
    ]
