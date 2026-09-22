"""Typed application errors.

Pure Python on purpose: domain code raises these without depending on FastAPI.
`app.api.error_handlers` turns them into JSON responses.
"""

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class FieldError:
    field: str
    message: str


class AppError(Exception):
    status_code = 500
    code = "internal_error"
    default_detail = "Something went wrong. Try again later."

    def __init__(self, detail: str | None = None) -> None:
        self.detail = detail or self.default_detail
        self.fields: list[FieldError] | None = None
        super().__init__(self.detail)


class BadRequestError(AppError):
    status_code = 400
    code = "bad_request"
    default_detail = "The request is invalid."


class NotAuthenticatedError(AppError):
    status_code = 401
    code = "not_authenticated"
    default_detail = "Sign in to continue."


class SessionExpiredError(AppError):
    status_code = 401
    code = "session_expired"
    default_detail = "Your session has expired. Sign in again."


class InvalidGoogleTokenError(AppError):
    status_code = 401
    code = "invalid_google_token"
    default_detail = "Google sign-in failed. Try again."


class ForbiddenError(AppError):
    status_code = 403
    code = "forbidden"
    default_detail = "You do not have permission to do this."


class DomainNotAllowedError(AppError):
    status_code = 403
    code = "domain_not_allowed"
    default_detail = "Sign in with your company Google account."


class EmailNotVerifiedError(AppError):
    status_code = 403
    code = "email_not_verified"
    default_detail = "Your Google email address is not verified."


class UserDeactivatedError(AppError):
    status_code = 403
    code = "user_deactivated"
    default_detail = "Your account is deactivated. Contact the tech lead."


class NotFoundError(AppError):
    status_code = 404
    code = "not_found"
    default_detail = "The requested item was not found."


class ConflictError(AppError):
    status_code = 409
    code = "conflict"
    default_detail = "The request conflicts with the current state."


class UserAlreadyExistsError(ConflictError):
    code = "user_already_exists"
    default_detail = "A user with this email already exists."


class LastTechLeadError(ConflictError):
    code = "last_tech_lead"
    default_detail = "Raise needs at least one active tech lead."


class CannotDeactivateSelfError(ConflictError):
    code = "cannot_deactivate_self"
    default_detail = "You cannot deactivate your own account."


class UserIsProjectLeadError(ConflictError):
    code = "user_is_project_lead"
    default_detail = "This user leads a project. Choose a new lead first."


class ProjectArchivedError(ConflictError):
    code = "project_archived"
    default_detail = "This project is archived. Restore it first."


class ProjectKeyTakenError(ConflictError):
    code = "project_key_taken"
    default_detail = "A project with this key already exists."


class ProjectNameTakenError(ConflictError):
    code = "project_name_taken"
    default_detail = "A project with this name already exists."


class AlreadyProjectMemberError(ConflictError):
    code = "already_project_member"
    default_detail = "This user is already a member of the project."


class CannotRemoveProjectLeadError(ConflictError):
    code = "cannot_remove_project_lead"
    default_detail = "The project lead cannot be removed. Choose a new lead first."


class TicketConflictError(ConflictError):
    code = "ticket_conflict"
    default_detail = "This ticket was changed by someone else. Refresh and try again."


class InvalidTransitionError(ConflictError):
    code = "invalid_transition"
    default_detail = "This action is not available for this ticket. Refresh and try again."


class ValidationError(AppError):
    status_code = 422
    code = "validation_error"
    default_detail = "Some fields are invalid."

    def __init__(self, fields: list[FieldError], detail: str | None = None) -> None:
        super().__init__(detail)
        self.fields = fields


class RateLimitedError(AppError):
    status_code = 429
    code = "rate_limited"
    default_detail = "Too many attempts. Wait a minute and try again."


class GoogleUnavailableError(AppError):
    status_code = 502
    code = "google_unavailable"
    default_detail = "Google sign-in is unavailable right now. Try again shortly."


def error_body(code: str, detail: str, fields: list[FieldError] | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"error": code, "detail": detail}
    if fields is not None:
        body["fields"] = [{"field": item.field, "message": item.message} for item in fields]
    return body
