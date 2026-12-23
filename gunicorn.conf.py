"""Gunicorn settings. Each one is here on purpose; see the README's tuning notes."""

import multiprocessing
import os

bind = f"0.0.0.0:{os.environ.get('PORT', '8000')}"  # hosts such as Render set PORT

# Sync workers: one request per process at a time. The usual starting point is
# 2 x CPUs + 1; measure with k6 and adjust. Set WEB_CONCURRENCY to override.
workers = int(os.environ.get("WEB_CONCURRENCY", multiprocessing.cpu_count() * 2 + 1))
worker_class = "sync"

timeout = 30  # kill a worker stuck on one request for 30 s
graceful_timeout = 30  # on deploy, let in-flight requests finish
keepalive = 5  # Nginx reuses connections to Gunicorn

# Restart each worker after about 1,000 requests, so a slow memory leak can't grow
# for ever. The jitter stops every worker restarting at the same moment.
max_requests = 1000
max_requests_jitter = 100

accesslog = "-"
errorlog = "-"
access_log_format = '{"remote":"%({x-forwarded-for}i)s","method":"%(m)s","path":"%(U)s","status":%(s)s,"ms":%(M)s}'
forwarded_allow_ips = "*"  # only Nginx can reach us, inside the Docker network
