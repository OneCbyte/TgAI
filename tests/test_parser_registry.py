from parsers.lenta import LentaParser
from parsers.rbc import RbcParser
from parsers.registry import (
    PARSERS,
    ParserRegistry,
    create_parser,
    get_parser_factory,
)


def test_default_registry_resolves_site_parsers() -> None:
    assert PARSERS["lenta"] is LentaParser
    assert PARSERS["rbc"] is RbcParser
    assert get_parser_factory("lenta") is LentaParser
    assert get_parser_factory("lenta", kind="site") is LentaParser
    assert isinstance(create_parser("rbc", kind="site"), RbcParser)


def test_registry_extends_by_kind_without_enum() -> None:
    class FakeTelegramParser:
        async def get_news(self, *args, **kwargs):
            return []

    registry = ParserRegistry()
    registry.register("site", "lenta", LentaParser)
    registry.register("telegram", "tg_123", FakeTelegramParser)

    assert registry.resolve("tg_123", kind="telegram") is FakeTelegramParser
    assert isinstance(
        registry.create("tg_123", kind="telegram"),
        FakeTelegramParser,
    )
    assert registry.resolve("unknown", kind="telegram") is None


def test_registry_kind_default_and_config_override() -> None:
    class DefaultParser:
        pass

    class ConfiguredParser:
        pass

    registry = ParserRegistry()
    registry.register_default("telegram", DefaultParser)
    registry.register("site", "lenta", LentaParser)
    registry.register("site", "custom", ConfiguredParser)

    assert registry.resolve("any", kind="telegram") is DefaultParser
    assert (
        registry.resolve(
            "lenta",
            kind="site",
            config={"parser": "custom"},
        )
        is ConfiguredParser
    )
