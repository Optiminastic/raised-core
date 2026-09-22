from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.core.config import Settings
from app.core.constants import CLIENT_HEADER_NAME, CLIENT_HEADER_VALUE
from app.core.errors import LastTechLeadError
from app.main import create_app
from tests.conftest import TEST_FRONTEND_ORIGIN

WEB_CLIENT_HEADERS = {CLIENT_HEADER_NAME: CLIENT_HEADER_VALUE}


def test_health_returns_ok(bare_client: TestClient) -> None:
    response = bare_client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_unknown_route_uses_the_error_format(bare_client: TestClient) -> None:
    response = bare_client.get("/api/does-not-exist")

    assert response.status_code == 404
    assert response.json()["error"] == "not_found"


def test_mutation_without_client_header_is_rejected(bare_client: TestClient) -> None:
    response = bare_client.post("/api/anything", headers={CLIENT_HEADER_NAME: ""})

    assert response.status_code == 403
    assert response.json() == {
        "error": "forbidden",
        "detail": "Requests must come from the Raise web app.",
    }


def test_mutation_with_client_header_reaches_routing(bare_client: TestClient) -> None:
    response = bare_client.post("/api/anything")

    assert response.status_code == 404


def test_app_errors_use_their_status_and_code(settings: Settings) -> None:
    app = create_app(settings)

    @app.get("/api/test-conflict")
    def conflict() -> None:
        raise LastTechLeadError()

    with TestClient(app) as client:
        response = client.get("/api/test-conflict")

    assert response.status_code == 409
    assert response.json() == {
        "error": "last_tech_lead",
        "detail": "Raise needs at least one active tech lead.",
    }


def test_validation_errors_list_fields(settings: Settings) -> None:
    app = create_app(settings)

    class Payload(BaseModel):
        display_name: str

    @app.post("/api/test-validation")
    def validate(payload: Payload) -> dict[str, str]:
        return {"display_name": payload.display_name}

    with TestClient(app, headers=WEB_CLIENT_HEADERS) as client:
        response = client.post("/api/test-validation", json={})

    body = response.json()
    assert response.status_code == 422
    assert body["error"] == "validation_error"
    assert body["fields"][0]["field"] == "display_name"


def test_unexpected_errors_hide_details(settings: Settings) -> None:
    app = create_app(settings)

    @app.get("/api/test-crash")
    def crash() -> None:
        raise RuntimeError("internal detail that must not leak")

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/api/test-crash")

    assert response.status_code == 500
    assert response.json() == {
        "error": "internal_error",
        "detail": "Something went wrong. Try again later.",
    }


def test_cors_preflight_allows_the_frontend_origin(bare_client: TestClient) -> None:
    response = bare_client.options(
        "/api/health",
        headers={
            "Origin": TEST_FRONTEND_ORIGIN,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type,x-raise-client",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == TEST_FRONTEND_ORIGIN
    assert response.headers["access-control-allow-credentials"] == "true"


def test_cors_preflight_rejects_other_origins(bare_client: TestClient) -> None:
    response = bare_client.options(
        "/api/health",
        headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"},
    )

    assert response.status_code == 400
