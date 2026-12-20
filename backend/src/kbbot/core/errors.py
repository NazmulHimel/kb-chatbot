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


class PayloadTooLarge(ValidationFailed):
    """An upload or download is bigger than the configured limit."""

    code = "payload-too-large"


class UnsafeSQL(DomainError):  # noqa: N818
    """Generated SQL failed the safety validator."""

    code = "unsafe-sql"


class LLMUnavailable(DomainError):  # noqa: N818
    """The language model provider cannot be reached or keeps failing."""

    code = "llm-unavailable"


class RateLimited(DomainError):  # noqa: N818
    """The caller, the tenant or an upstream provider hit a rate limit."""

    code = "rate-limited"


class ServiceUnavailable(DomainError):  # noqa: N818
    """The server cannot take the request right now (e.g. it is shutting down)."""

    code = "service-unavailable"


class FetchFailed(DomainError):  # noqa: N818
    """A web page could not be downloaded (network error or an HTTP error status)."""

    code = "fetch-failed"


class LLMOutputInvalid(DomainError):  # noqa: N818
    """The model kept returning output that does not match the requested schema."""

    code = "llm-invalid-output"
