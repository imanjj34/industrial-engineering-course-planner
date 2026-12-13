import os

bind = "0.0.0.0:" + os.environ.get("PORT", "8000")
workers = 2
worker_class = "sync"
timeout = 120
graceful_timeout = 30
keepalive = 5
umask = 0o007
accesslog = "-"
errorlog = "-"
capture_output = True
# Railway persistent disk at /data — SQLite db lives there if
# DATABASE_URL=sqlite:////data/app.db is set in Railway env.
worker_tmp_dir = "/data"
