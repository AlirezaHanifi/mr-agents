"""Runtime settings of the payments demo API, read from the environment."""

import os

DATABASE_URL = os.environ["DATABASE_URL"]
REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
LEDGER_URL = os.environ.get("LEDGER_URL", "http://ledger.example.internal")
DB_POOL_SIZE = int(os.environ.get("DB_POOL_SIZE", "10"))
IDEMPOTENCY_TTL_HOURS = int(os.environ.get("IDEMPOTENCY_TTL_HOURS", "24"))
