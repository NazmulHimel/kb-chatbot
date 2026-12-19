"""Compare the application database's Alembic revision with the latest migration."""

from __future__ import annotations

from pathlib import Path

from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine


def head_revision(script_location: Path) -> str | None:
    """Latest migration id in ``script_location``; None if the folder is not available."""
    if not (script_location / "versions").is_dir():
        return None
    return ScriptDirectory(str(script_location)).get_current_head()


async def current_revision(engine: AsyncEngine) -> str | None:
    """Revision stamped in the database; None if it was never migrated."""
    try:
        async with engine.connect() as conn:
            result = await conn.execute(text("SELECT version_num FROM alembic_version"))
            row = result.first()
    except SQLAlchemyError:
        return None
    return str(row[0]) if row else None
