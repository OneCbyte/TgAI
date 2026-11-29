from parsers.lenta import LentaParser


# Source code -> parser factory. To connect a new source, add its parser here and
# register topic mappings via db.repos.upsert_source_topic(...).
PARSERS = {
    "lenta": LentaParser,
}


__all__ = ["PARSERS"]
