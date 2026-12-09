import pytest


@pytest.fixture(autouse=True)
def isolate_process_local_rate_limits():
    """Keep API tests independent when DEBUG uses the in-process limiter."""
    from app.core import rate_limit

    rate_limit._memory_counters.clear()
    yield
    rate_limit._memory_counters.clear()
