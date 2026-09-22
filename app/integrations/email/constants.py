"""Tunable values for outgoing email."""

SMTP_TIMEOUT_SECONDS = 20
# Used in Message-ID when the sender address has no domain.
MESSAGE_ID_FALLBACK_DOMAIN = "raise.invalid"

PRODUCT_NAME = "Raise"
# Shown as the actor when the system acted, for example an automatic reassignment.
SYSTEM_ACTOR_NAME = "Raise"
TICKET_LINK_SCHEMES = frozenset({"http", "https"})
