"""Create operator-only local secrets without printing them or overwriting .env."""
from pathlib import Path
import secrets
from cryptography.fernet import Fernet

root = Path(__file__).resolve().parents[1]
target = root / ".env"
if target.exists():
    raise SystemExit(".env already exists; it was not changed")
text = (root / ".env.example").read_text()
text = text.replace("SYMBIOT_SESSION_SECRET=", "SYMBIOT_SESSION_SECRET=" + secrets.token_urlsafe(48), 1)
text = text.replace("SYMBIOT_ENCRYPTION_KEY=", "SYMBIOT_ENCRYPTION_KEY=" + Fernet.generate_key().decode(), 1)
target.write_text(text)
print("Created backend/.env with private local session/encryption keys. Enter provider settings there, never in chat.")
