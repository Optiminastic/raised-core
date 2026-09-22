from app.core.errors import InvalidGoogleTokenError
from app.domain.users import GoogleIdentity, IdentityClaims
from app.integrations.oidc import AuthorizationRequest
from tests.conftest import COMPANY_DOMAIN

DEFAULT_GOOGLE_NAME = "Google User"
DEFAULT_GOOGLE_PICTURE = "https://lh3.googleusercontent.com/a/test-avatar"


def make_identity(
    email: str,
    *,
    subject: str | None = None,
    email_verified: bool = True,
    hosted_domain: str | None = COMPANY_DOMAIN,
    name: str | None = DEFAULT_GOOGLE_NAME,
    picture: str | None = DEFAULT_GOOGLE_PICTURE,
) -> GoogleIdentity:
    normalized = email.strip().lower()
    return GoogleIdentity(
        subject=subject or f"google-{normalized}",
        email=normalized,
        email_verified=email_verified,
        hosted_domain=hosted_domain,
        name=name,
        picture=picture,
    )


class FakeGoogleVerifier:
    """Stands in for Google: returns the identity registered for a credential string."""

    def __init__(self) -> None:
        self._identities: dict[str, GoogleIdentity] = {}

    def register(self, credential: str, identity: GoogleIdentity) -> None:
        self._identities[credential] = identity

    def verify(self, credential: str) -> GoogleIdentity:
        identity = self._identities.get(credential)
        if identity is None:
            raise InvalidGoogleTokenError()
        return identity


DEFAULT_OIDC_NAME = "Optiminastic User"
DEFAULT_OIDC_PICTURE = "https://lh3.googleusercontent.com/a/optid-avatar"


def make_claims(
    email: str,
    *,
    subject: str | None = None,
    email_verified: bool = True,
    employee_id: str | None = None,
    employee_code: str | None = None,
    department: str | None = "Engineering",
    name: str | None = DEFAULT_OIDC_NAME,
    picture: str | None = DEFAULT_OIDC_PICTURE,
) -> IdentityClaims:
    normalized = email.strip().lower()
    return IdentityClaims(
        subject=subject or f"kc-{normalized}",
        email=normalized,
        email_verified=email_verified,
        name=name,
        picture=picture,
        employee_id=employee_id,
        employee_code=employee_code,
        department=department,
    )


class FakeOidcClient:
    """Stands in for Optiminastic ID.

    Mirrors the real client's contract, including the parts that exist to be
    checked: it refuses an unknown code, a code_verifier that does not match the
    one issued, and a nonce that does not match the one issued.
    """

    def __init__(self, *, authorization_endpoint: str = "https://id.example.test/auth") -> None:
        self._endpoint = authorization_endpoint
        self._by_code: dict[str, IdentityClaims] = {}
        self.issued: list[AuthorizationRequest] = []

    def register(self, code: str, claims: IdentityClaims) -> None:
        self._by_code[code] = claims

    def authorization_request(self, *, redirect_uri: str) -> AuthorizationRequest:
        request = AuthorizationRequest(
            url=f"{self._endpoint}?redirect_uri={redirect_uri}",
            state=f"state-{len(self.issued)}",
            nonce=f"nonce-{len(self.issued)}",
            code_verifier=f"verifier-{len(self.issued)}",
        )
        self.issued.append(request)
        return request

    def exchange_code(
        self, *, code: str, code_verifier: str, nonce: str, redirect_uri: str
    ) -> IdentityClaims:
        claims = self._by_code.get(code)
        if claims is None:
            raise InvalidGoogleTokenError()
        issued = next((r for r in self.issued if r.nonce == nonce), None)
        if issued is None or issued.code_verifier != code_verifier:
            raise InvalidGoogleTokenError()
        return claims
