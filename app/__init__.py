from collections.abc import Mapping
from io import BytesIO

from flask import Flask, Request
from sqlalchemy import inspect, text
from werkzeug.security import generate_password_hash

from .config import Config
from .extensions import csrf, db, limiter


class MemoryOnlyRequest(Request):
    def _get_file_stream(
        self, total_content_length, filename, content_type, content_length=None
    ):
        return BytesIO()


def create_app(config_object=None):
    app = Flask(__name__, instance_relative_config=True)
    app.request_class = MemoryOnlyRequest
    app.config.from_object(Config)
    if config_object is not None:
        if isinstance(config_object, Mapping):
            app.config.from_mapping(config_object)
        else:
            app.config.from_object(config_object)

    db.init_app(app)
    csrf.init_app(app)
    limiter.init_app(app)
    _add_course_term_column_for_existing_databases(app)

    if app.config["ADMIN_PASSWORD"] and not app.config["ADMIN_PASSWORD_HASH"]:
        app.config["ADMIN_PASSWORD_HASH"] = generate_password_hash(
            app.config["ADMIN_PASSWORD"]
        )
    app.config["ADMIN_PASSWORD"] = None

    from . import models  # noqa: F401
    from .blueprints.admin import admin_bp
    from .blueprints.admin import views  # noqa: F401
    from .blueprints.student import student_bp
    from .blueprints.student import views as student_views  # noqa: F401

    with app.app_context():
        existing_tables = set(inspect(db.engine).get_table_names())
        if {"courses", "students"} <= existing_tables:
            db.metadata.create_all(
                db.engine,
                tables=[models.PreRegisteredCourse.__table__],
            )

    app.register_blueprint(student_bp)
    app.register_blueprint(admin_bp, url_prefix="/admin")

    return app


def _add_course_term_column_for_existing_databases(app):
    with app.app_context():
        inspector = inspect(db.engine)
        if "courses" not in inspector.get_table_names():
            return
        columns = {column["name"] for column in inspector.get_columns("courses")}
        if "term_number" not in columns:
            with db.engine.begin() as connection:
                connection.execute(text("ALTER TABLE courses ADD COLUMN term_number INTEGER"))
