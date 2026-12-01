from parsers.lenta import LentaParser
from parsers.rbc import RbcParser


# Source code -> parser factory. To connect a new source, add its parser here and
# register topic mappings via db.repos.upsert_source_topic(...).
PARSERS = {
    "lenta": LentaParser,
    "rbc": RbcParser,
}


__all__ = ["PARSERS"]
