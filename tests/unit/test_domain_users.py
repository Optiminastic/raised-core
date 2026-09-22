import pytest

from app.core.errors import DomainNotAllowedError, EmailNotVerifiedError, LastTechLeadError
from app.domain.enums import UserStatus
from app.domain.users import (
    GoogleIdentity,
    default_display_name,
    ensure_active_tech_lead_remains,
    ensure_identity_allowed,
    is_email_in_domain,
    normalize_email,
    removes_active_tech_lead,
    should_bootstrap_tech_lead,
    status_after_reactivation,
)

DOMAIN = "optiminastic.com"


def make_identity(
    *,
    email: str = "dev@optiminastic.com",
    email_verified: bool = True,
    hosted_domain: str | None = DOMAIN,
) -> GoogleIdentity:
    return GoogleIdentity(
        subject="google-sub-1",
        email=email,
        email_verified=email_verified,
        hosted_domain=hosted_domain,
        name="Dev",
        picture=None,
    )


def test_normalize_email_trims_and_lowercases() -> None:
    assert normalize_email("  Dev.One@Optiminastic.COM ") == "dev.one@optiminastic.com"


@pytest.mark.parametrize(
    ("email", "expected"),
    [
        ("dev@optiminastic.com", True),
        ("DEV@OPTIMINASTIC.COM", True),
        ("dev@evil-optiminastic.com", False),
        ("dev@optiminastic.com.evil.io", False),
        ("dev@gmail.com", False),
    ],
)
def test_is_email_in_domain(email: str, expected: bool) -> None:
    assert is_email_in_domain(email, DOMAIN) is expected


@pytest.mark.parametrize(
    ("email", "expected"),
    [
        ("john.doe@optiminastic.com", "John Doe"),
        ("a_b-c@optiminastic.com", "A B C"),
        ("dev@optiminastic.com", "Dev"),
    ],
)
def test_default_display_name(email: str, expected: str) -> None:
    assert default_display_name(email) == expected


def test_company_identity_is_allowed() -> None:
    ensure_identity_allowed(make_identity(), DOMAIN)


def test_unverified_email_is_rejected() -> None:
    with pytest.raises(EmailNotVerifiedError):
        ensure_identity_allowed(make_identity(email_verified=False), DOMAIN)


@pytest.mark.parametrize("hosted_domain", [None, "gmail.com", "evil.com"])
def test_other_hosted_domains_are_rejected(hosted_domain: str | None) -> None:
    with pytest.raises(DomainNotAllowedError):
        ensure_identity_allowed(make_identity(hosted_domain=hosted_domain), DOMAIN)


def test_email_outside_the_domain_is_rejected_even_with_matching_hd() -> None:
    with pytest.raises(DomainNotAllowedError):
        ensure_identity_allowed(make_identity(email="dev@gmail.com"), DOMAIN)


@pytest.mark.parametrize(
    ("before_is_tech_lead", "before_status", "after_is_tech_lead", "after_status", "expected"),
    [
        (True, UserStatus.ACTIVE, False, UserStatus.ACTIVE, True),
        (True, UserStatus.ACTIVE, True, UserStatus.DEACTIVATED, True),
        (True, UserStatus.ACTIVE, True, UserStatus.ACTIVE, False),
        (False, UserStatus.ACTIVE, False, UserStatus.DEACTIVATED, False),
        (True, UserStatus.INVITED, False, UserStatus.INVITED, False),
    ],
)
def test_removes_active_tech_lead(
    before_is_tech_lead: bool,
    before_status: UserStatus,
    after_is_tech_lead: bool,
    after_status: UserStatus,
    expected: bool,
) -> None:
    result = removes_active_tech_lead(
        before_is_tech_lead=before_is_tech_lead,
        before_status=before_status,
        after_is_tech_lead=after_is_tech_lead,
        after_status=after_status,
    )

    assert result is expected


def test_last_active_tech_lead_cannot_be_removed() -> None:
    with pytest.raises(LastTechLeadError):
        ensure_active_tech_lead_remains(active_tech_lead_count=1)


def test_tech_lead_can_be_removed_while_another_remains() -> None:
    ensure_active_tech_lead_remains(active_tech_lead_count=2)


@pytest.mark.parametrize(
    ("has_signed_in", "expected"),
    [(True, UserStatus.ACTIVE), (False, UserStatus.INVITED)],
)
def test_status_after_reactivation(has_signed_in: bool, expected: UserStatus) -> None:
    assert status_after_reactivation(has_signed_in=has_signed_in) is expected


@pytest.mark.parametrize(
    ("email", "active_tech_lead_count", "expected"),
    [
        ("Tech.Lead@optiminastic.com", 0, True),
        ("tech.lead@optiminastic.com", 1, False),
        ("dev@optiminastic.com", 0, False),
    ],
)
def test_should_bootstrap_tech_lead(
    email: str, active_tech_lead_count: int, expected: bool
) -> None:
    result = should_bootstrap_tech_lead(
        email=email,
        tech_lead_email="tech.lead@optiminastic.com",
        active_tech_lead_count=active_tech_lead_count,
    )

    assert result is expected
