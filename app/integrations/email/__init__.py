"""Outgoing email for notifications.

- `base`: `OutgoingEmail` and the `EmailSender` protocol that services depend on.
- `templates`: ticket notification emails (subject, plain text, and HTML).
- `smtp`: the SMTP implementation.
- `delivery`: `send_quietly` for background tasks, which never raises.
- `recording`: an in-memory fake for tests.
- `factory`: builds the configured sender from settings.
"""
