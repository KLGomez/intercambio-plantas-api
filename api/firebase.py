"""Firebase ID tokens. Only the verified subject identifies an application user."""

import re
import time
from collections.abc import Awaitable, Callable

import jwt
from cryptography import x509
from fastapi import HTTPException

CERTS = "https://www.googleapis.com/robot/v1/metadata/x509/securetoken@system.gserviceaccount.com"
KeySource = Callable[[], Awaitable[tuple[dict[str, str], str]]]


class Firebase:
    def __init__(self, project: str, fetch_keys: KeySource):
        self.project = project
        self.fetch_keys = fetch_keys
        self.keys = {}
        self.expires = 0.0

    async def verify(self, token: str) -> str:
        if not self.project:
            raise HTTPException(503, "Firebase sin configurar")
        invalid = HTTPException(
            401, "Token inválido o vencido", headers={"WWW-Authenticate": "Bearer"}
        )
        try:
            header = jwt.get_unverified_header(token)
            kid = header.get("kid")
            if header.get("alg") != "RS256" or not isinstance(kid, str) or not kid:
                raise invalid
            if time.monotonic() >= self.expires:
                try:
                    certs, cache = await self.fetch_keys()
                    keys = {
                        key: x509.load_pem_x509_certificate(pem.encode()).public_key()
                        for key, pem in certs.items()
                    }
                    if not keys:
                        raise ValueError("empty key set")
                    age = re.search(r"\bmax-age=(\d+)", cache)
                    self.keys = keys
                    self.expires = time.monotonic() + (int(age[1]) if age else 0)
                except Exception as exc:
                    raise HTTPException(
                        503, "No se pudo verificar la identidad"
                    ) from exc
            if kid not in self.keys:
                raise invalid
            claims = jwt.decode(
                token,
                self.keys[kid],
                algorithms=["RS256"],
                audience=self.project,
                issuer=f"https://securetoken.google.com/{self.project}",
                options={
                    "require": ["sub", "exp", "iat", "auth_time", "iss", "aud"],
                    "strict_aud": True,
                },
            )
            uid = claims["sub"]
            if not isinstance(uid, str) or not 1 <= len(uid.strip()) <= 128:
                raise invalid
            if (
                type(claims["auth_time"]) is not int
                or not 0 < claims["auth_time"] <= time.time()
            ):
                raise invalid
            provider = claims.get("firebase")
            if not isinstance(provider, dict) or provider.get(
                "sign_in_provider"
            ) not in ("google.com", "facebook.com"):
                raise invalid
            return uid
        except (jwt.InvalidTokenError, TypeError, ValueError, OverflowError) as exc:
            raise invalid from exc
