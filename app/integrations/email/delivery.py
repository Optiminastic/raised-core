import logging

from app.integrations.email.base import EmailSender, OutgoingEmail
from app.integrations.email.errors import EmailDeliveryError


def send_quietly(
    sender: EmailSender, message: OutgoingEmail, *, logger: logging.Logger, reference: str
) -> bool:
    """Send from a background task. Never raises; returns whether the message was delivered.

    Logs only `reference` (for example a notification id) and error class names: never the
    recipient, subject, body, or exception messages, which can contain the address.
    """
    try:
        sender.send(message)
    except EmailDeliveryError as exc:
        logger.warning("Email for %s was not delivered: %s", reference, _error_classes(exc))
        return False
    except Exception as exc:
        logger.error("Email for %s failed unexpectedly: %s", reference, _error_classes(exc))
        return False
    logger.info("Email for %s was delivered", reference)
    return True


def _error_classes(exc: BaseException) -> str:
    cause = exc.__cause__
    if cause is None:
        return type(exc).__name__
    return f"{type(exc).__name__} caused by {type(cause).__name__}"
