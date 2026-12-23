"""Check a hand-edited or learned query before it becomes an example for the SQL model."""

from __future__ import annotations

from kbbot.application.sql.schema_catalog import SchemaCatalog, readable_columns
from kbbot.application.sql.validator import SQLValidator
from kbbot.core.errors import SQLExecutionFailed, ValidationFailed
from kbbot.domain.ports import ClockPort, ShopDatabasePort


class CheckSQL:
    """The safety rules of generated SQL, plus a test run on the tenant's data."""

    def __init__(
        self,
        *,
        validator: SQLValidator,
        catalog: SchemaCatalog,
        shop: ShopDatabasePort,
        clock: ClockPort,
        timeout_s: float = 5.0,
    ) -> None:
        self._validator = validator
        self._catalog = catalog
        self._shop = shop
        self._clock = clock
        self._timeout_s = timeout_s

    async def execute(self, tenant_id: str, sql: str) -> None:
        """:class:`UnsafeSQL` if a rule is broken, :class:`ValidationFailed` if it does not run.

        The database's own message ("no such column") is passed on: only admins get here, and
        they need it to correct the query.
        """
        tables = await self._catalog.tables()
        query = self._validator.validate(
            sql, tenant_id=tenant_id, tables=readable_columns(tables), now=self._clock.now()
        )
        try:
            await self._shop.execute_readonly(
                query.sql, params=query.params, timeout_s=self._timeout_s
            )
        except SQLExecutionFailed as exc:
            raise ValidationFailed(f"The query does not run: {exc.detail or exc.message}") from exc
