from collections.abc import Callable

from contracts.interfaces import NewsParser
from parsers.lenta import LentaParser
from parsers.rbc import RbcParser
from parsers.telegram import build_telegram_parser


ParserFactory = Callable[[], NewsParser]
ConfigParserFactory = Callable[[str, dict | None], NewsParser]


class ParserRegistry:
    """Maps source kind and source code to a parser factory.

    A source-specific parser is selected by ``source_code``. A kind-level
    default can be registered for sources whose parser does not depend on a
    concrete code (for example, future Telegram sources). ``config['parser']``
    may explicitly select one of the registered factories.
    """

    def __init__(self) -> None:
        self._by_kind: dict[str, dict[str, ParserFactory]] = {}
        self._defaults: dict[str, ParserFactory] = {}
        self._config_by_kind: dict[str, dict[str, ConfigParserFactory]] = {}
        self._config_defaults: dict[str, ConfigParserFactory] = {}

    def register(
        self,
        kind: str,
        source_code: str,
        factory: ParserFactory,
    ) -> None:
        self._by_kind.setdefault(kind, {})[source_code] = factory

    def register_default(self, kind: str, factory: ParserFactory) -> None:
        self._defaults[kind] = factory

    def register_config(
        self,
        kind: str,
        source_code: str,
        factory: ConfigParserFactory,
    ) -> None:
        self._config_by_kind.setdefault(kind, {})[source_code] = factory

    def register_config_default(
        self,
        kind: str,
        factory: ConfigParserFactory,
    ) -> None:
        self._config_defaults[kind] = factory

    def factories_for_kind(self, kind: str) -> dict[str, ParserFactory]:
        return self._by_kind.setdefault(kind, {})

    def resolve_config(
        self,
        source_code: str,
        kind: str | None = None,
        config: dict | None = None,
    ) -> ConfigParserFactory | None:
        if kind is None:
            for factories in self._config_by_kind.values():
                if source_code in factories:
                    return factories[source_code]
            return None

        factories = self._config_by_kind.get(kind, {})
        configured_parser = (config or {}).get("parser")
        if (
            isinstance(configured_parser, str)
            and configured_parser in factories
        ):
            return factories[configured_parser]
        return factories.get(source_code) or self._config_defaults.get(kind)

    def resolve(
        self,
        source_code: str,
        kind: str | None = None,
        config: dict | None = None,
    ) -> ParserFactory | None:
        if kind is None:
            for factories in self._by_kind.values():
                if source_code in factories:
                    return factories[source_code]
            return None

        factories = self._by_kind.get(kind, {})
        configured_parser = (config or {}).get("parser")
        if (
            isinstance(configured_parser, str)
            and configured_parser in factories
        ):
            return factories[configured_parser]
        return factories.get(source_code) or self._defaults.get(kind)

    def create(
        self,
        source_code: str,
        kind: str | None = None,
        config: dict | None = None,
    ) -> NewsParser | None:
        config_factory = self.resolve_config(source_code, kind, config)
        if config_factory is not None:
            return config_factory(source_code, config)
        factory = self.resolve(source_code, kind, config)
        if factory is None:
            return None
        return factory()


PARSER_REGISTRY = ParserRegistry()
PARSER_REGISTRY.register("site", "lenta", LentaParser)
PARSER_REGISTRY.register("site", "rbc", RbcParser)
PARSER_REGISTRY.register_config_default("telegram", build_telegram_parser)

# Backward-compatible source-code map for DevSplit and existing callers.
PARSERS = PARSER_REGISTRY.factories_for_kind("site")


def get_parser_factory(
    source_code: str,
    kind: str | None = None,
    config: dict | None = None,
) -> ParserFactory | None:
    return PARSER_REGISTRY.resolve(source_code, kind, config)


def create_parser(
    source_code: str,
    kind: str | None = None,
    config: dict | None = None,
) -> NewsParser | None:
    return PARSER_REGISTRY.create(source_code, kind, config)


__all__ = [
    "PARSERS",
    "PARSER_REGISTRY",
    "ParserRegistry",
    "ParserFactory",
    "ConfigParserFactory",
    "get_parser_factory",
    "create_parser",
]
