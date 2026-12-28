import hashlib
import json
from cryptography.fernet import Fernet
from fastapi import HTTPException


def digest(value: str):
    return hashlib.sha256(value.encode()).hexdigest()


class Vault:
    def __init__(self, key: str):
        self.fernet = Fernet(key.encode()) if key else None

    def seal(self, value: dict):
        if not self.fernet:
            raise HTTPException(503, "Platform secret storage is not configured")
        return self.fernet.encrypt(json.dumps(value).encode()).decode()

    def open(self, value: str):
        if not self.fernet:
            raise HTTPException(503, "Platform secret storage is not configured")
        return json.loads(self.fernet.decrypt(value.encode()))
