from app.core.errors import AppError


class StorageUnavailableError(AppError):
    status_code = 502
    code = "storage_error"
    default_detail = "File storage is unavailable right now. Try again shortly."
