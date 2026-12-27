"""A stand-in for Cognito, for the tests that sign in: a test signing key and a fake token
endpoint, so nothing goes over the network."""

import time

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

BASE = "https://recipes.example.com"
ENV = {
    "AWS_REGION": "us-east-1",
    "COGNITO_USER_POOL_ID": "us-east-1_Example",
    "COGNITO_CLIENT_ID": "client-123",
    "COGNITO_CLIENT_SECRET": "client-secret-value",
    "COGNITO_DOMAIN": "https://example.auth.us-east-1.amazoncognito.com",
    "APP_BASE_URL": BASE,
    "SESSION_SECRET": "s" * 40,
}
ISSUER = "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_Example"
POOL_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
SAME_SITE = {"origin": BASE}


class FakeCognito:
    """The token endpoint: hands back an ID token for whoever `signs_in_as` names."""

    def __init__(self):
        self.subject = "sub-1"
        self.email = "user1@example.com"
        self.name = "User 1"
        self.nonce = ""

    def post_form(self, _url, _data, _headers):
        now = int(time.time())
        claims = {
            "iss": ISSUER,
            "aud": "client-123",
            "sub": self.subject,
            "token_use": "id",
            "nonce": self.nonce,
            "email": self.email,
            "name": self.name,
            "iat": now,
            "exp": now + 3600,
        }
        return {"id_token": jwt.encode(claims, POOL_KEY, algorithm="RS256")}

    def signing_key(self, _token):
        return POOL_KEY.public_key()
