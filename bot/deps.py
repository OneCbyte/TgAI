from db.session import make_engine, make_session_factory

engine = make_engine()
session_factory = make_session_factory(engine)