"""Import-only verifier for the existing PBKDF2 records with binary salts.

New passwords use authentik's normal Django hasher. A successful old-password
login is transparently upgraded by Django; no plaintext password is migrated.
"""
import base64
import hashlib
import hmac
from django.contrib.auth.hashers import BasePasswordHasher, mask_hash


class TeamPBKDF2Hasher(BasePasswordHasher):
    algorithm = "team_pbkdf2_sha256"

    def encode(self, password, salt, iterations=600000):
        raw_salt = base64.b64decode(salt, validate=True)
        derived = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), raw_salt, iterations)
        digest = base64.b64encode(derived).decode("ascii")
        return f"{self.algorithm}${iterations}${salt}${digest}"

    def decode(self, encoded):
        algorithm, iterations, salt, digest = encoded.split("$")
        iterations = int(iterations)
        if algorithm != self.algorithm or not 100000 <= iterations <= 2000000:
            raise ValueError("Unsupported imported password record")
        if len(base64.b64decode(salt, validate=True)) != 16 or len(base64.b64decode(digest, validate=True)) != 32:
            raise ValueError("Invalid imported password record")
        return {"algorithm": algorithm, "iterations": iterations, "salt": salt, "hash": digest}

    def verify(self, password, encoded):
        try:
            record = self.decode(encoded)
            return hmac.compare_digest(encoded, self.encode(password, record["salt"], record["iterations"]))
        except (ValueError, TypeError, OverflowError):
            return False

    def safe_summary(self, encoded):
        record = self.decode(encoded)
        return {**record, "salt": mask_hash(record["salt"]), "hash": mask_hash(record["hash"])}

    def must_update(self, encoded):
        return True

    def harden_runtime(self, password, encoded):
        pass
