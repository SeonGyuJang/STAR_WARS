"""STAR WARS - Smart Topic Analysis & Rating : Worthwise Article Research System.

A Claude agent that reads new papers, rates them and publishes a dashboard."""
import logging
import os


def create_app(start_scheduler: bool = True):
    from flask import Flask

    from . import config, db, web

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    db.init_db()
    from . import jobs

    # On Fly.io one machine runs everything, so a run still marked as running
    # was cut off by a restart or deploy: free it now instead of in 3 hours.
    db.mark_stale_runs(max_age_hours=0 if config.ON_FLY and not jobs.remote() else 3)

    app = Flask(__name__)
    if config.ON_FLY:  # behind Fly's proxy: links use https and the public host name
        from werkzeug.middleware.proxy_fix import ProxyFix

        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=0, x_proto=1, x_host=1)
    app.config["SECRET_KEY"] = config.SECRET_KEY
    app.config["MAX_CONTENT_LENGTH"] = 200 * 1024 * 1024  # PDF uploads (60MB each)
    app.register_blueprint(web.bp)

    # Under the Flask debug reloader only the child process should schedule.
    in_reloader_parent = app.debug and os.environ.get("WERKZEUG_RUN_MAIN") != "true"
    if start_scheduler and config.SCHEDULER_ENABLED and not in_reloader_parent:
        from . import scheduler

        scheduler.start()
    return app
