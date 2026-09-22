"""Pure user rules: identity checks, email handling, and tech lead invariants."""

from dataclasses import dataclass

from app.core.errors import DomainNotAllowedError, EmailNotVerifiedError, LastTechLeadError
from app.domain.enums import UserStatus

MINIMUM_ACTIVE_TECH_LEADS = 1
NAME_SEPARATORS = (".", "_", "-")


@dataclass(frozen=True)
class GoogleIdentity:
    subject: str
    email: str
    email_verified: bool
    hosted_domain: str | None
    name: str | None
    picture: str | None


@dataclass(frozen=True)
class IdentityClaims:
    """An identity asserted by Optiminastic ID rather than by Google directly."""

    subject: str
    email: str
    email_verified: bool
    name: str | None
    picture: str | None
    # Empty until id-sync has stamped this person. Callers must tolerate None
    # and fall back to matching on email rather than refusing the sign-in.
    employee_id: str | None = None
    employee_code: str | None = None
    department: str | None = None


def normalize_email(email: str) -> str:
    return email.strip().lower()


def is_email_in_domain(email: str, domain: str) -> bool:
    return normalize_email(email).endswith(f"@{domain.strip().lower()}")


def default_display_name(email: str) -> str:
    """Readable name from an email local part: 'john.doe@x' becomes 'John Doe'."""
    local_part = normalize_email(email).split("@", 1)[0]
    for separator in NAME_SEPARATORS:
        local_part = local_part.replace(separator, " ")
    words = local_part.split()
    return " ".join(word.capitalize() for word in words) or normalize_email(email)


def ensure_claims_allowed(claims: "IdentityClaims", allowed_domain: str) -> None:
    """Domain gate for tokens minted by Optiminastic ID.

    Keycloak ID tokens carry NO `hd` claim - that is Google's, and it does not
    survive brokering. Porting the `hd` check across would read an absent claim
    and let everyone through, so the check here is the email suffix instead.

    This duplicates the realm's own hosted-domain restriction on purpose. It is
    one comparison, and it is what holds if the realm is ever misconfigured.
    """
    if not claims.email_verified:
        raise EmailNotVerifiedError()
    domain = allowed_domain.strip().lower()
    if not is_email_in_domain(claims.email, domain):
        raise DomainNotAllowedError(f"Sign in with your @{domain} account.")


def ensure_identity_allowed(identity: GoogleIdentity, allowed_domain: str) -> None:
    if not identity.email_verified:
        raise EmailNotVerifiedError()
    domain = allowed_domain.strip().lower()
    hosted_domain = (identity.hosted_domain or "").lower()
    if hosted_domain != domain or not is_email_in_domain(identity.email, domain):
        raise DomainNotAllowedError(f"Sign in with your @{domain} Google account.")


def removes_active_tech_lead(
    *,
    before_is_tech_lead: bool,
    before_status: UserStatus,
    after_is_tech_lead: bool,
    after_status: UserStatus,
) -> bool:
    was_active_tech_lead = before_is_tech_lead and before_status == UserStatus.ACTIVE
    will_be_active_tech_lead = after_is_tech_lead and after_status == UserStatus.ACTIVE
    return was_active_tech_lead and not will_be_active_tech_lead


def ensure_active_tech_lead_remains(*, active_tech_lead_count: int) -> None:
    """Call only when a change removes an active tech lead; count includes that person."""
    if active_tech_lead_count <= MINIMUM_ACTIVE_TECH_LEADS:
        raise LastTechLeadError()


def status_after_reactivation(*, has_signed_in: bool) -> UserStatus:
    return UserStatus.ACTIVE if has_signed_in else UserStatus.INVITED


def should_bootstrap_tech_lead(
    *, email: str, tech_lead_email: str, active_tech_lead_count: int
) -> bool:
    return active_tech_lead_count == 0 and normalize_email(email) == normalize_email(
        tech_lead_email
    )
