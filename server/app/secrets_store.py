"""Encrypts the CGM app-account password at rest.

The key lives only on this server, in its own file next to the database. No
one types it, sees it, or copies it between machines, so this stays an
implementation detail, not another password or API key for anyone to manage.
"""
from cryptography.fernet import Fernet

from . import config

_KEY_PATH = None
_fernet = None


def _key_path():
    global _KEY_PATH
    if _KEY_PATH is None:
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        _KEY_PATH = config.DATA_DIR / "secret.key"
    return _KEY_PATH


def _get_fernet() -> Fernet:
    global _fernet
    if _fernet is not None:
        return _fernet
    path = _key_path()
    if path.exists():
        key = path.read_bytes()
    else:
        key = Fernet.generate_key()
        path.write_bytes(key)
        path.chmod(0o600)
    _fernet = Fernet(key)
    return _fernet


def encrypt(plaintext: str) -> str:
    return _get_fernet().encrypt(plaintext.encode()).decode()


def decrypt(token: str) -> str:
    return _get_fernet().decrypt(token.encode()).decode()
