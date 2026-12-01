from collections.abc import Mapping

from flask import Flask
from werkzeug.security import generate_password_hash

from .config import Config
from .extensions import csrf, db, limiter


def create_app(config_object=None):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(Config)
    if config_object is not None:
        if isinstance(config_object, Mapping):
            app.config.from_mapping(config_object)
        else:
            app.config.from_object(config_object)

    db.init_app(app)
    csrf.init_app(app)
    limiter.init_app(app)

    if app.config["ADMIN_PASSWORD"] and not app.config["ADMIN_PASSWORD_HASH"]:
        app.config["ADMIN_PASSWORD_HASH"] = generate_password_hash(
            app.config["ADMIN_PASSWORD"]
        )
    app.config["ADMIN_PASSWORD"] = None

    from . import models  # noqa: F401
    from .blueprints.admin import admin_bp
    from .blueprints.admin import views  # noqa: F401
    from .blueprints.student import student_bp

    app.register_blueprint(student_bp)
    app.register_blueprint(admin_bp, url_prefix="/admin")

    return app
