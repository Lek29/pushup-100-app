import os

# Settings() rejects a blank password at import. Pytest has no .env in CI.
os.environ.setdefault("APP_ACCESS_PASSWORD", "test-password")
