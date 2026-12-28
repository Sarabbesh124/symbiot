import hmac

import jwt
from fastapi import HTTPException

from .config import Settings


class Auth:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.keys = jwt.PyJWKClient(settings.oidc_jwks_url, timeout=5) if settings.oidc_jwks_url else None

    def authenticate(self, token: str) -> str:
        if not token or len(token) > 8192:
            raise HTTPException(401, "Invalid credentials", headers={"WWW-Authenticate": "Bearer"})
        if self.settings.auth_mode == "tokens":
            if not self.settings.users:
                raise HTTPException(503, "Authentication is not configured")
            for owner, secret in self.settings.users.items():
                if hmac.compare_digest(token.encode(), secret.get_secret_value().encode()):
                    return owner
        else:
            if not self.keys or not self.settings.oidc_issuer or not self.settings.oidc_audience:
                raise HTTPException(503, "OIDC authentication is not configured")
            try:
                key = self.keys.get_signing_key_from_jwt(token)
                claims = jwt.decode(
                    token, key.key, algorithms=["RS256", "ES256"],
                    audience=self.settings.oidc_audience, issuer=self.settings.oidc_issuer,
                    options={"require": ["exp", "iat", "sub"]}, leeway=5,
                )
                if isinstance(claims["sub"], str) and 0 < len(claims["sub"]) <= 128:
                    return claims["sub"]
            except jwt.PyJWKClientConnectionError:
                raise HTTPException(503, "Identity provider is unavailable") from None
            except jwt.PyJWTError:
                pass
        raise HTTPException(401, "Invalid credentials", headers={"WWW-Authenticate": "Bearer"})
