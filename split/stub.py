import logging

from contracts.interfaces import Split


logger = logging.getLogger(__name__)


class SplitStub(Split):
    async def collect(self, topic_code: str) -> int:
        logger.info("[stub] collect topic=%s", topic_code)
        return 0

    async def cluster(self, topic_code: str) -> int:
        logger.info("[stub] cluster topic=%s", topic_code)
        return 0


__all__ = ["SplitStub"]
