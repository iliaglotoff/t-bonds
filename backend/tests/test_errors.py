from bond_agent.errors import (
    is_inflight_budget_error,
    is_provider_security_denial,
    is_retryable_model_error,
    is_transient_provider_rate_limit,
)


class FakeAPIError(Exception):
    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


def test_recognizes_provider_security_policy_denial() -> None:
    error = FakeAPIError("Access denied by security policy.", 403)

    assert is_provider_security_denial(error) is True


def test_does_not_retry_unrelated_permission_denial() -> None:
    error = FakeAPIError("Invalid API key", 403)

    assert is_provider_security_denial(error) is False


def test_recognizes_shared_pool_rate_limit() -> None:
    error = FakeAPIError("Model is temporarily rate-limited in shared pool", 429)

    assert is_transient_provider_rate_limit(error) is True


def test_recognizes_temporary_inflight_budget_error() -> None:
    error = FakeAPIError("in_flight_budget_exhausted; retry after in-flight requests", 402)

    assert is_inflight_budget_error(error) is True


def test_retries_unavailable_model_endpoint() -> None:
    assert is_retryable_model_error(FakeAPIError("No endpoints found", 404)) is True


def test_retries_generic_rate_limit_and_provider_failure() -> None:
    assert is_retryable_model_error(FakeAPIError("Too many requests", 429)) is True
    assert is_retryable_model_error(FakeAPIError("Bad gateway", 502)) is True


def test_does_not_retry_bad_request_or_invalid_key() -> None:
    assert is_retryable_model_error(FakeAPIError("Bad request", 400)) is False
    assert is_retryable_model_error(FakeAPIError("Invalid API key", 403)) is False


def test_retries_connection_timeout_without_status_code() -> None:
    assert is_retryable_model_error(Exception("Request timed out")) is True
