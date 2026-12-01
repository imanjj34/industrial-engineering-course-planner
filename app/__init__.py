from collections.abc import Mapping

from flask import Flask

from .config import Config
from .extensions import db


def create_app(config_object=None):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(Config)
    if config_object is not None:
        if isinstance(config_object, Mapping):
            app.config.from_mapping(config_object)
        else:
            app.config.from_object(config_object)

    db.init_app(app)

    from . import models  # noqa: F401
    from .blueprints.admin import admin_bp
    from .blueprints.student import student_bp

    app.register_blueprint(student_bp)
    app.register_blueprint(admin_bp, url_prefix="/admin")

    return app
