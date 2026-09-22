class EmailDeliveryError(Exception):
    """The message could not be handed to the mail server.

    Not an `AppError`: email is sent after the response and must never fail a request.
    The message never includes the recipient; the original error is kept as `__cause__`.
    """

    def __init__(self, detail: str = "Email delivery failed.") -> None:
        super().__init__(detail)
