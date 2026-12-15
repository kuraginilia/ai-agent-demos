"""Run portable Alembic migrations; Vercel invokes this before a deployment is released."""

import sys
from alembic import command
from alembic.config import Config
from app.config import ROOT, Settings


def main():
    settings = Settings()
    if settings.app_env != "local" and not settings.database_url.startswith(("postgres://", "postgresql")):
        print("Migration blocked: production requires DATABASE_URL for Postgres.")
        return 1
    try:
        command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
    except Exception as exc:
        # Connection errors can contain credentials. Do not emit their raw messages in build logs.
        print(f"Migration failed ({type(exc).__name__}); check the database connection and permissions.")
        return 1
    print("Database migrations applied.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
