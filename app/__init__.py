import os
from collections.abc import Mapping
from io import BytesIO

from flask import Flask, Request, jsonify
from sqlalchemy import event, inspect, text
from werkzeug.security import generate_password_hash

from .config import Config
from .security import init_security
from .site_info import SITE
from .extensions import csrf, db, limiter
from .services.course_types import TYPE_ORDER, course_type_info
from .services.scheduler import display_day, display_parity, to_jalali, to_jalali_datetime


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

    if not app.config.get("SECRET_KEY"):
        app.logger.warning("SECRET_KEY is not set; sessions and CSRF will fail until configured.")

    init_security(app)          # first, so the HTTPS rules run before CSRF/login code
    db.init_app(app)
    _configure_sqlite(app)
    csrf.init_app(app)
    limiter.init_app(app)
    _add_missing_columns_for_existing_databases(app)

    if app.config["ADMIN_PASSWORD"] and not app.config["ADMIN_PASSWORD_HASH"]:
        app.config["ADMIN_PASSWORD_HASH"] = generate_password_hash(
            app.config["ADMIN_PASSWORD"]
        )
    if app.config["ADMIN_PASSWORD"] and len(app.config["ADMIN_PASSWORD"]) < 10:
        app.logger.warning("ADMIN_PASSWORD is shorter than 10 characters; use a longer one.")
    app.config["ADMIN_PASSWORD"] = None
    os.environ.pop("ADMIN_PASSWORD", None)     # the plain text is only needed once, to hash it

    from . import models  # noqa: F401
    from .blueprints.admin import admin_bp
    from .blueprints.admin import views  # noqa: F401
    from .blueprints.student import student_bp
    from .blueprints.student import views as student_views  # noqa: F401

    with app.app_context():
        if app.config.get("AUTO_CREATE_TABLES", True):
            db.create_all()
            _drop_single_column_prefix_unique(app)
            from .services.majors import backfill_majors

            backfill_majors()
            # Long-inactive guest accounts go; students are never touched.
            from .services.guest_cleanup import purge_stale_guests

            try:
                purge_stale_guests()
            except Exception:
                db.session.rollback()
                app.logger.warning("Stale guest cleanup failed at startup.", exc_info=True)
        db.engine.dispose()

    app.jinja_env.globals.update(
        course_type_info=course_type_info,
        course_type_order=TYPE_ORDER,
        display_parity=display_parity,
        display_day=display_day,
        jalali=to_jalali,
        jalali_datetime=to_jalali_datetime,
    )

    @app.context_processor
    def inject_site():
        import jdatetime

        return {"site": SITE, "jalali_year": jdatetime.date.today().year}

    @app.get("/health")
    def healthcheck():
        return jsonify({"status": "ok"}), 200

    app.register_blueprint(student_bp)
    app.register_blueprint(admin_bp, url_prefix="/admin")

    return app


def _configure_sqlite(app):
    """Enable WAL mode and busy timeout for file-backed SQLite databases."""
    uri = app.config.get("SQLALCHEMY_DATABASE_URI", "")
    if not uri.startswith("sqlite:///") or uri in {"sqlite://", "sqlite:///:memory:"}:
        return
    with app.app_context():
        @event.listens_for(db.engine, "connect")
        def _set_sqlite_pragma(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA busy_timeout=5000;")
            cursor.execute("PRAGMA foreign_keys=ON;")
            cursor.close()


_ADDITIVE_COLUMNS = {
    "courses": {"term_number": "INTEGER", "note": "TEXT"},
    "offerings": {"gender": "VARCHAR(10)"},
    "sessions": {"kind": "VARCHAR(10)", "location": "VARCHAR(300)"},
    "exams": {"exam_type": "VARCHAR(20) DEFAULT 'پایان‌ترم'"},
    "charts": {"elective_units": "INTEGER", "major_id": "INTEGER"},
    "students": {
        "current_term": "INTEGER",
        "passed_units": "INTEGER",
        "chart_id": "INTEGER",
        "major_id": "INTEGER",
        "gender": "VARCHAR(10)",
        "track_id": "INTEGER",
        "welcomed_at": "DATETIME",
        "is_guest": "BOOLEAN NOT NULL DEFAULT FALSE",
        "created_at": "DATETIME",
        "profile_at": "DATETIME",
        "last_seen_at": "DATETIME",
    },
}

# Catalog tables that became per-chart (chart_id in the primary key). They only
# hold what the admin uploads, so an old database is rebuilt and re-uploaded.
_CATALOG_TABLES = (
    "exams", "sessions", "offerings", "dependencies",
    "course_conditions", "course_equivalents", "course_alternatives", "courses",
)


# Tables of removed features (PDF import / pre-registration / saved selection).
# They reference offerings, so they must go before a catalog is replaced.
_LEGACY_TABLES = ("pre_registered", "pre_registered_courses", "selected_courses")


def _add_missing_columns_for_existing_databases(app):
    """Add newer nullable columns to databases created by older versions."""
    with app.app_context():
        inspector = inspect(db.engine)
        tables = set(inspector.get_table_names())
        legacy = [name for name in _LEGACY_TABLES if name in tables]
        if legacy:
            with db.engine.begin() as connection:
                for name in legacy:
                    connection.execute(text(f"DROP TABLE IF EXISTS {name}"))
            inspector = inspect(db.engine)
            tables = set(inspector.get_table_names())
        if "courses" in tables and "chart_id" not in {
            column["name"] for column in inspector.get_columns("courses")
        }:
            app.logger.warning(
                "Old catalog tables found: rebuilding them for per-chart catalogs; "
                "re-upload the term Excel files in the admin panel."
            )
            with db.engine.begin() as connection:
                for name in _CATALOG_TABLES:
                    connection.execute(text(f"DROP TABLE IF EXISTS {name}"))
            inspector = inspect(db.engine)
            tables = set(inspector.get_table_names())
        for table, columns in _ADDITIVE_COLUMNS.items():
            if table not in tables:
                continue
            existing = {column["name"] for column in inspector.get_columns(table)}
            for name, ddl in columns.items():
                if name not in existing:
                    with db.engine.begin() as connection:
                        connection.execute(
                            text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
                        )


def _sqlite_prefix_unique(connection):
    """True when the charts table still has a unique rule on entry_prefix alone."""
    for row in connection.execute(text("PRAGMA index_list(charts)")).mappings():
        if not row["unique"]:
            continue
        columns = [
            item["name"]
            for item in connection.execute(
                text(f"PRAGMA index_info('{row['name']}')")
            ).mappings()
        ]
        if columns == ["entry_prefix"]:
            return True
    return False


def _drop_single_column_prefix_unique(app):
    """Charts used to be unique by entry prefix alone; now it is unique per major."""
    from .models import Chart

    if "charts" not in inspect(db.engine).get_table_names():
        return

    if db.engine.dialect.name == "sqlite":
        with db.engine.begin() as connection:
            if not _sqlite_prefix_unique(connection):
                return
            app.logger.warning("Rebuilding the charts table: entry prefixes are now unique per major.")
            # SQLite cannot drop a constraint: copy the rows into a fresh table.
            connection.execute(text("ALTER TABLE charts RENAME TO charts_old"))
            for row in connection.execute(text("PRAGMA index_list(charts_old)")).mappings():
                if row["origin"] == "c":            # created with CREATE INDEX
                    connection.execute(text(f'DROP INDEX IF EXISTS "{row["name"]}"'))
            Chart.__table__.create(connection)
            old_columns = {c["name"] for c in inspect(connection).get_columns("charts_old")}
            shared = ", ".join(c.name for c in Chart.__table__.columns if c.name in old_columns)
            connection.execute(
                text(f"INSERT INTO charts ({shared}) SELECT {shared} FROM charts_old")
            )
            connection.execute(text("DROP TABLE charts_old"))
        return

    inspector = inspect(db.engine)
    constraints = [
        u for u in inspector.get_unique_constraints("charts")
        if list(u["column_names"]) == ["entry_prefix"] and u.get("name")
    ]
    indexes = [
        i for i in inspector.get_indexes("charts")
        if i.get("unique") and list(i["column_names"]) == ["entry_prefix"] and i.get("name")
    ]
    with db.engine.begin() as connection:
        for item in constraints:
            connection.execute(text(f'ALTER TABLE charts DROP CONSTRAINT "{item["name"]}"'))
        for item in indexes:
            connection.execute(text(f'DROP INDEX "{item["name"]}"'))
