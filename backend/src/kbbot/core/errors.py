"""Domain error hierarchy.

These exceptions carry no HTTP or framework knowledge, so the domain and application layers
can raise them freely. :mod:`kbbot.core.error_handlers` maps them to RFC 7807 responses.
"""

from __future__ import annotations


class DomainError(Exception):
    """Base class for expected business errors."""

    code: str = "domain-error"

    def __init__(self, message: str = "") -> None:
        super().__init__(message)
        self.message = message


class NotFound(DomainError):  # noqa: N818 - names follow the domain vocabulary
    """A requested entity does not exist (for this tenant)."""

    code = "not-found"


class ValidationFailed(DomainError):  # noqa: N818
    """Input breaks a business rule."""

    code = "validation-failed"


class Conflict(DomainError):  # noqa: N818
    """The object changed since the caller read it."""

    code = "conflict"


class PayloadTooLarge(ValidationFailed):
    """An upload or download is bigger than the configured limit."""

    code = "payload-too-large"


class UnsafeSQL(DomainError):  # noqa: N818
    """Generated SQL failed the safety validator."""

    code = "unsafe-sql"


class SQLExecutionFailed(DomainError):  # noqa: N818
    """A validated query failed or timed out on the shop database.

    ``message`` is safe to show to users. ``detail`` is the database's own error text: for
    logs and for the Text-to-SQL repair prompt, never for the HTTP response.
    """

    code = "sql-execution-failed"

    def __init__(
        self,
        message: str = "The data query could not be run.",
        *,
        detail: str = "",
        timed_out: bool = False,
    ) -> None:
        super().__init__(message)
        self.detail = detail
        self.timed_out = timed_out


class SQLNotAnswerable(DomainError):  # noqa: N818
    """The shop data cannot answer the question (the model wrote no query, and said why)."""

    code = "sql-not-answerable"


class LLMUnavailable(DomainError):  # noqa: N818
    """The language model provider cannot be reached or keeps failing."""

    code = "llm-unavailable"


class RateLimited(DomainError):  # noqa: N818
    """The caller, the tenant or an upstream provider hit a rate limit."""

    code = "rate-limited"

    def __init__(self, message: str = "", *, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after  # seconds, sent as Retry-After when known


class Unauthenticated(DomainError):  # noqa: N818
    """No valid login: the token is missing, expired or wrong, or so are e-mail and password."""

    code = "unauthenticated"


class Forbidden(DomainError):  # noqa: N818
    """Logged in, but the role does not allow this."""

    code = "forbidden"


class ServiceUnavailable(DomainError):  # noqa: N818
    """The server cannot take the request right now (e.g. it is shutting down)."""

    code = "service-unavailable"


class FetchFailed(DomainError):  # noqa: N818
    """A web page could not be downloaded (network error or an HTTP error status)."""

    code = "fetch-failed"


class LLMOutputInvalid(DomainError):  # noqa: N818
    """The model kept returning output that does not match the requested schema."""

    code = "llm-invalid-output"


# What an ``LLMPort`` call can raise. Steps that only improve an answer (rewriting, routing)
# catch these and carry on with a default.
LLM_ERRORS: tuple[type[DomainError], ...] = (LLMUnavailable, RateLimited, LLMOutputInvalid)
