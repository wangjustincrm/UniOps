"""The provider's secrets: passwords (bcrypt, Q9), client secrets (stored as SHA-256, compared in constant time) and the
signing key (RS256 only, from a file the deployment makes with mode 600; never logged, never in a repr).

bcrypt hashes only the first 72 bytes of a password. bcrypt 5 refuses a longer one instead of cutting it, so the
provider cuts it the way passlib and bcrypt 4 did (today's UniOps hashes were made that way): the same password
verifies before and after the move."""
from __future__ import annotations

import hashlib
import hmac
import os
import stat
from dataclasses import dataclass, field
from functools import lru_cache

import bcrypt
from joserfc.jwk import RSAKey

BCRYPT_ROUNDS = 12  # the cost of new hashes; a stored hash below it is made again at the next sign-in
_MAX_BYTES = 72


@lru_cache(maxsize=4)
def _dummy(rounds: int) -> bytes:
    """Verified when nobody matches the sign-in name, at today's cost: as every stored hash comes to have it (made
    again at sign-in), a wrong name costs as long as a wrong password."""
    return bcrypt.hashpw(b"not anyone's password", bcrypt.gensalt(rounds))


def needs_rehash(password_hash: str) -> bool:
    """A hash made at a lower cost than today's (an older one, or one moved from elsewhere)."""
    try:
        return int(password_hash.split("$")[2]) < BCRYPT_ROUNDS
    except (IndexError, ValueError):
        return False


def _bytes(password: str) -> bytes:
    return password.encode("utf-8")[:_MAX_BYTES]


def hash_password(password: str, *, rounds: int | None = None) -> str:
    """`rounds` (else today's BCRYPT_ROUNDS) below the default is for tests only (a hash keeps its own cost:
    verifying needs no setting)."""
    if not password:
        raise ValueError("an empty password")
    return bcrypt.hashpw(_bytes(password), bcrypt.gensalt(rounds or BCRYPT_ROUNDS)).decode("ascii")


def new_password_problem(password: str, min_length: int) -> str | None:
    """Why a password cannot be SET, in plain words (None: it can). Over 72 bytes is refused rather than cut: bcrypt
    would read only its start (note §5.1). Verifying still cuts, so imported hashes keep working."""
    if len(password) < min_length:
        return f"The password needs at least {min_length} characters."
    if len(password.encode("utf-8")) > _MAX_BYTES:
        return ("The password is too long: at most 72 bytes (fewer characters when it has accents, other alphabets "
                "or symbols).")
    return None


def verify_password(password: str, password_hash: str | None) -> bool:
    """True when the password matches; with no hash (nobody, or no password set) a dummy check runs and says False.
    Blocking (bcrypt's whole cost): an async caller runs it with `asyncio.to_thread`, as hash_password."""
    if not password_hash:
        bcrypt.checkpw(_bytes(password or "x"), _dummy(BCRYPT_ROUNDS))
        return False
    try:
        return bcrypt.checkpw(_bytes(password), password_hash.encode("ascii"))
    except ValueError:  # not a bcrypt hash
        return False


def secret_hash(secret: str) -> str:
    """What a client's configuration keeps: the hex SHA-256 of its secret (a long random value, so no slow hash)."""
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def secret_matches(secret: str | None, stored_hash: str) -> bool:
    """Constant time over the hashes; no secret never matches."""
    if not secret:
        return False
    return hmac.compare_digest(secret_hash(secret).encode(), stored_hash.encode())


class SigningKeyError(ValueError):
    pass


@dataclass(frozen=True)
class SigningKey:
    """The provider's RS256 key: `kid` is its RFC 7638 thumbprint; `public_jwks` the only part ever served."""
    kid: str
    _key: RSAKey = field(repr=False)

    @classmethod
    def from_pem(cls, pem: str | bytes) -> SigningKey:
        try:
            key = RSAKey.import_key(pem)
        except Exception:  # noqa: BLE001 — never echo the input
            raise SigningKeyError("the signing key is not an RSA private key in PEM") from None
        if not key.is_private:
            raise SigningKeyError("the signing key has no private part")
        if key.raw_value.key_size < 2048:
            raise SigningKeyError("the signing key is shorter than 2048 bits")
        kid = key.thumbprint()
        return cls(kid, RSAKey.import_key(pem, parameters={"kid": kid, "use": "sig", "alg": "RS256"}))

    @classmethod
    def from_file(cls, path: str) -> SigningKey:
        """Refused when the file is readable by anyone but its owner (mode 600 expected)."""
        mode = os.stat(path).st_mode
        if mode & (stat.S_IRWXG | stat.S_IRWXO):
            raise SigningKeyError(f"the signing key file {path} must be readable by its owner only (chmod 600)")
        with open(path, "rb") as f:
            return cls.from_pem(f.read())

    @property
    def private(self) -> RSAKey:
        return self._key

    def public_jwks(self) -> dict:
        return {"keys": [self._key.as_dict(private=False)]}

    def __repr__(self) -> str:
        return f"SigningKey(kid={self.kid!r})"
