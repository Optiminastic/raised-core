"""Turn exceptions into the standard error body: {"error": code, "detail": message}."""

from collections.abc import Sequence

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.errors import AppError, FieldError, ValidationError, error_body
from app.core.logging import describe_exception, get_logger

logger = get_logger("errors")

HTTP_ERROR_CODES = {
    400: "bad_request",
    401: "not_authenticated",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
}
LOCATION_PREFIXES = {"body", "query", "path", "header", "cookie"}
REQUEST_FIELD = "request"
GENERIC_HTTP_ERROR_CODE = "http_error"
GENERIC_HTTP_ERROR_DETAIL = "The request failed."


def _field_name(location: Sequence[object]) -> str:
    parts = [str(part) for part in location if part not in LOCATION_PREFIXES]
    return ".".join(parts) or REQUEST_FIELD


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def handle_app_error(_: Request, exc: AppError) -> JSONResponse:
        if exc.status_code >= 500:
            logger.error("Request failed with %s", exc.code)
        return JSONResponse(
            status_code=exc.status_code, content=error_body(exc.code, exc.detail, exc.fields)
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        fields = [FieldError(_field_name(item["loc"]), item["msg"]) for item in exc.errors()]
        return JSONResponse(
            status_code=ValidationError.status_code,
            content=error_body(ValidationError.code, ValidationError.default_detail, fields),
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = HTTP_ERROR_CODES.get(exc.status_code, GENERIC_HTTP_ERROR_CODE)
        detail = exc.detail if isinstance(exc.detail, str) else GENERIC_HTTP_ERROR_DETAIL
        return JSONResponse(
            status_code=exc.status_code, content=error_body(code, detail), headers=exc.headers
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        # No exc_info: exception messages can hold SQL parameters or email addresses.
        logger.error(
            "Unhandled error in %s %s: %s",
            request.method,
            request.url.path,
            describe_exception(exc),
        )
        return JSONResponse(
            status_code=AppError.status_code,
            content=error_body(AppError.code, AppError.default_detail),
        )
