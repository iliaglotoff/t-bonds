from ..auth import AuthStore
from ..alerts import AlertStore
from ..config import Settings

if __name__ == "__main__":
    settings = Settings()
    raise SystemExit(0 if AlertStore(AuthStore(settings.auth_db_path, settings.auth_dsn)).weekly_available() else 1)
