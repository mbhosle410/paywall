"""Two ways in, both through the shared Keycloak realm.

- KeycloakJWTAuthentication: API callers send a Bearer access token. We verify it
  ourselves against Keycloak's public keys (cached), so no call to Keycloak per request.
  A front end's user token and the Newsroom API's service token both work this way.
- KeycloakOIDCBackend: the account pages sign people in through the browser with the
  code flow and PKCE (mozilla-django-oidc), and keep a Django session.

Either way the user is a Django user whose username is the Keycloak ID (`sub`), the
same ID the Newsroom API uses, so one person is one identity in both services.
"""

from dataclasses import dataclass, field
from functools import lru_cache

import jwt
from django.conf import settings
from django.contrib.auth import get_user_model
from mozilla_django_oidc.auth import OIDCAuthenticationBackend
from rest_framework import authentication, exceptions


@dataclass
class TokenClaims:
    sub: str
    roles: list[str] = field(default_factory=list)
    client_id: str | None = None  # set for service accounts (client credentials)


@lru_cache
def jwks_client() -> jwt.PyJWKClient:
    # Caches keys, and refetches when a token arrives with an unknown key ID (rotation).
    return jwt.PyJWKClient(settings.OIDC_OP_JWKS_ENDPOINT, cache_keys=True, lifespan=3600)


def verify_token(token: str) -> dict:
    key = jwks_client().get_signing_key_from_jwt(token)
    return jwt.decode(
        token,
        key.key,
        algorithms=["RS256"],
        audience=settings.OIDC_AUDIENCE,
        issuer=settings.OIDC_ISSUER,
        options={"require": ["exp", "iss", "aud", "sub"]},
    )


class KeycloakJWTAuthentication(authentication.BaseAuthentication):
    keyword = "Bearer"

    def authenticate(self, request):
        header = authentication.get_authorization_header(request).decode()
        if not header.startswith(f"{self.keyword} "):
            return None  # let the next authenticator (the session) try
        try:
            claims = verify_token(header[len(self.keyword) + 1 :])
        except jwt.ExpiredSignatureError:
            raise exceptions.AuthenticationFailed("Token expired") from None
        except jwt.PyJWTError:
            raise exceptions.AuthenticationFailed("Invalid token") from None

        user, _ = get_user_model().objects.get_or_create(username=claims["sub"], defaults={"email": claims.get("email", "")})
        token = TokenClaims(
            sub=claims["sub"],
            roles=claims.get("realm_access", {}).get("roles", []),
            client_id=claims.get("client_id") or claims.get("azp"),
        )
        return user, token

    def authenticate_header(self, request):
        return self.keyword  # makes DRF answer 401 (not 403) when the token is missing


class KeycloakOIDCBackend(OIDCAuthenticationBackend):
    """Uses the Keycloak ID as the username instead of the email address."""

    def filter_users_by_claims(self, claims):
        return self.UserModel.objects.filter(username=claims.get("sub"))

    def create_user(self, claims):
        return self.UserModel.objects.create_user(
            username=claims["sub"],
            email=claims.get("email", ""),
            first_name=claims.get("given_name", ""),
            last_name=claims.get("family_name", ""),
        )

    def update_user(self, user, claims):
        user.email = claims.get("email", user.email)
        user.first_name = claims.get("given_name", user.first_name)
        user.save(update_fields=["email", "first_name"])
        return user
