"""CORS: only FRONTEND_ORIGIN may read responses with credentials (spec: Defenses).

Any other origin, including look-alikes of the frontend origin, gets no
Access-Control-Allow-Origin, so browsers neither expose responses nor send the preflighted
mutations that carry the Raise client header.
"""

import pytest
from fastapi.testclient import TestClient

from app.core.constants import CLIENT_HEADER_NAME
from tests.conftest import TEST_FRONTEND_ORIGIN

ALLOW_ORIGIN = "access-control-allow-origin"
ALLOW_CREDENTIALS = "access-control-allow-credentials"
ALLOW_METHODS = "access-control-allow-methods"
ALLOW_HEADERS = "access-control-allow-headers"
PREFLIGHT_REJECTED_STATUS = 400
READ_PATH = "/api/health"
MUTATION_PATH = "/api/tickets"
OTHER_ORIGINS = [
    "https://evil.example",
    f"{TEST_FRONTEND_ORIGIN}.evil.example",
    "http://localhost:3003",
    "https://localhost:3002",
    "http://127.0.0.1:3002",
    "null",
]


def preflight_headers(origin: str, method: str = "POST") -> dict[str, str]:
    return {
        "Origin": origin,
        "Access-Control-Request-Method": method,
        "Access-Control-Request-Headers": f"content-type,{CLIENT_HEADER_NAME.lower()}",
    }


def test_frontend_origin_reads_responses_with_credentials(client: TestClient) -> None:
    response = client.get(READ_PATH, headers={"Origin": TEST_FRONTEND_ORIGIN})

    assert response.headers[ALLOW_ORIGIN] == TEST_FRONTEND_ORIGIN
    assert response.headers[ALLOW_CREDENTIALS] == "true"
    assert "origin" in response.headers["vary"].lower()


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_frontend_origin_may_send_mutations_with_the_client_header(
    client: TestClient, method: str
) -> None:
    response = client.options(MUTATION_PATH, headers=preflight_headers(TEST_FRONTEND_ORIGIN, method))

    assert response.status_code == 200
    assert response.headers[ALLOW_ORIGIN] == TEST_FRONTEND_ORIGIN
    assert method in response.headers[ALLOW_METHODS]
    assert CLIENT_HEADER_NAME.lower() in response.headers[ALLOW_HEADERS].lower()


@pytest.mark.parametrize("origin", OTHER_ORIGINS)
def test_other_origins_cannot_read_responses(client: TestClient, origin: str) -> None:
    response = client.get(READ_PATH, headers={"Origin": origin})

    # Starlette always adds Allow-Credentials; without Allow-Origin browsers ignore it.
    assert response.status_code == 200
    assert ALLOW_ORIGIN not in response.headers


@pytest.mark.parametrize("origin", OTHER_ORIGINS)
def test_other_origins_fail_the_preflight_for_mutations(client: TestClient, origin: str) -> None:
    response = client.options(MUTATION_PATH, headers=preflight_headers(origin))

    assert response.status_code == PREFLIGHT_REJECTED_STATUS
    assert ALLOW_ORIGIN not in response.headers
