"""Start the browser test API with local test settings and no project dotenv."""

import os
import re
import secrets
import sys
from pathlib import Path

import uvicorn
from cryptography.fernet import Fernet
from sqlalchemy.engine import make_url


def main() -> None:
    raw_url = os.environ.get("E2E_DATABASE_URL", "")
    if not raw_url:
        raise SystemExit("Set E2E_DATABASE_URL to a disposable local flowsmith_e2e database.")
    url = make_url(raw_url)
    if (
        url.get_backend_name() != "postgresql"
        or url.host not in {"localhost", "127.0.0.1", "::1"}
        or not re.fullmatch(r"flowsmith_e2e(?:_[a-z0-9_]+)?", url.database or "")
        or url.query
    ):
        raise SystemExit("E2E_DATABASE_URL must name a local flowsmith_e2e database.")

    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "backend"))
    from app.config import Settings

    Settings.model_config["env_file"] = None
    os.environ.update(
        APP_ENV="staging",
        DATABASE_URL=raw_url,
        REDIS_URL="",
        REGISTRATION_MODE="open",
        REGISTRATION_BOOTSTRAP_TOKEN="",
        JWT_SECRET=secrets.token_urlsafe(48),
        CREDENTIALS_ENCRYPTION_KEY=Fernet.generate_key().decode(),
        API_CALL_MIN_INTERVAL_SECONDS="0",
        PROVIDER_RATE_LIMIT_ENABLED="false",
        ALLOW_SELF_SERVICE_REGISTRATION="true",
    )
    uvicorn.run("app.main:app", host="127.0.0.1", port=18000)


if __name__ == "__main__":
    main()
