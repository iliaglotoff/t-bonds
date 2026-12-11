from __future__ import annotations


def safe_error_message(exc: Exception, *secrets: str) -> str:
    """Return a useful error without echoing configured credentials."""

    message = str(exc)
    for secret in secrets:
        if secret:
            message = message.replace(secret, "[REDACTED]")
    return f"{type(exc).__name__}: {message}"


def is_provider_security_denial(exc: Exception) -> bool:
    """Recognize a provider content-policy 403 without treating every 403 as retryable."""

    status_code = getattr(exc, "status_code", None)
    message = str(exc).lower()
    return status_code == 403 and "security policy" in message


def is_transient_provider_rate_limit(exc: Exception) -> bool:
    """Recognize an upstream shared-pool limit that can be retried on another model."""

    status_code = getattr(exc, "status_code", None)
    message = str(exc).lower()
    return status_code == 429 and (
        "rate-limit" in message
        or "rate limit" in message
        or "shared_pool" in message
        or "shared pool" in message
    )


def is_retryable_model_error(exc: Exception) -> bool:
    """Recognize failures where trying a different model/provider is appropriate."""

    if isinstance(exc, TimeoutError):
        return True
    status_code = getattr(exc, "status_code", None)
    message = str(exc).lower()
    if is_provider_security_denial(exc) or status_code == 429:
        return True
    if status_code in {402, 404, 408, 409, 425}:  # 402 — на счёте OpenRouter нет денег: пробуем бесплатные
        return True
    if isinstance(status_code, int) and status_code >= 500:
        return True
    return any(
        marker in message
        for marker in (
            "no endpoints found",
            "no available provider",
            "model unavailable",
            "temporarily unavailable",
            "provider unavailable",
            "upstream provider error",
            "connection error",
            "request timed out",
            "timeout",
        )
    )


def is_inflight_budget_error(exc: Exception) -> bool:
    """Distinguish temporary unsettled-request budget from insufficient credits."""

    status_code = getattr(exc, "status_code", None)
    message = str(exc).lower()
    return status_code == 402 and (
        "in_flight_budget" in message or "in-flight requests" in message
    )


class MalformedToolCallError(RuntimeError):
    status_code = 502



class ModelResponseTimeout(TimeoutError):
    """The model completion exhausted its own deadline."""


class TInvestReadError(RuntimeError):
    """A temporary broker read failure outlasted the retry budget."""

    def __init__(self, operation: str) -> None:
        super().__init__(f"T-Invest read failed: {operation}")
