"""Local secret storage.

Credentials are encrypted with Fernet. On Windows the Fernet key itself is
sealed with DPAPI, so the encrypted database and key file are only usable by
the same Windows user on the same machine. On other platforms the key file is
created with owner-only permissions.
"""

from __future__ import annotations

import ctypes
import json
import os
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from app.config import KEY_PATH, ensure_dirs

_WINDOWS = sys.platform == "win32"
_KEY_MAGIC_DPAPI = b"MAILDESK-DPAPI-1\x00"
_KEY_MAGIC_RAW = b"MAILDESK-RAW-1\x00"

if _WINDOWS:
    from ctypes import wintypes

    class _DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_char)),
        ]

    _crypt32 = ctypes.windll.crypt32
    _kernel32 = ctypes.windll.kernel32
    _crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        wintypes.LPCWSTR,
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    _crypt32.CryptProtectData.restype = wintypes.BOOL
    _crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    _crypt32.CryptUnprotectData.restype = wintypes.BOOL
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.restype = ctypes.c_void_p


class EncryptionError(RuntimeError):
    pass


def _blob(data: bytes) -> tuple[_DATA_BLOB, ctypes.Array]:
    buffer = ctypes.create_string_buffer(data)
    blob = _DATA_BLOB(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    return blob, buffer


def _dpapi_protect(data: bytes) -> bytes:
    blob_in, keepalive_in = _blob(data)
    blob_out = _DATA_BLOB()
    ok = _crypt32.CryptProtectData(
        ctypes.byref(blob_in),
        "MailDesk local credential key",
        None,
        None,
        None,
        0x1,  # CRYPTPROTECT_UI_FORBIDDEN
        ctypes.byref(blob_out),
    )
    if not ok:
        raise ctypes.WinError()
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        _kernel32.LocalFree(blob_out.pbData)
        del keepalive_in


def _dpapi_unprotect(data: bytes) -> bytes:
    blob_in, keepalive_in = _blob(data)
    blob_out = _DATA_BLOB()
    description = wintypes.LPWSTR()
    ok = _crypt32.CryptUnprotectData(
        ctypes.byref(blob_in),
        ctypes.byref(description),
        None,
        None,
        None,
        0x1,
        ctypes.byref(blob_out),
    )
    if not ok:
        raise ctypes.WinError()
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        _kernel32.LocalFree(blob_out.pbData)
        if description:
            _kernel32.LocalFree(description)
        del keepalive_in


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=".key-", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise
    if os.name != "nt":
        try:
            path.chmod(0o600)
        except OSError:
            pass


_KEY_LOCK = threading.Lock()


def _load_key() -> bytes:
    """Load the Fernet key, creating it exactly once even under concurrency.

    Without the lock two threads could both observe a missing key file, each
    generate a different key, and the last writer would win: anything encrypted
    with the losing key becomes permanently unreadable.
    """
    ensure_dirs()
    with _KEY_LOCK:
        if not KEY_PATH.exists():
            key = Fernet.generate_key()
            if _WINDOWS:
                try:
                    payload = _KEY_MAGIC_DPAPI + _dpapi_protect(key)
                except OSError as exc:
                    raise EncryptionError(
                        "无法使用 Windows 凭据保护初始化本地密钥，请检查当前用户权限。"
                    ) from exc
            else:
                payload = _KEY_MAGIC_RAW + key
            _atomic_write(KEY_PATH, payload)
            return key

        payload = KEY_PATH.read_bytes()
        if payload.startswith(_KEY_MAGIC_DPAPI):
            if not _WINDOWS:
                raise EncryptionError(
                    "此密钥文件由 Windows DPAPI 创建，请在原 Windows 用户下运行。"
                )
            try:
                return _dpapi_unprotect(payload[len(_KEY_MAGIC_DPAPI) :])
            except OSError as exc:
                raise EncryptionError(
                    "无法解密本地密钥。它只能由创建它的 Windows 用户在此电脑上使用。"
                ) from exc
        if payload.startswith(_KEY_MAGIC_RAW):
            return payload[len(_KEY_MAGIC_RAW) :]
        # Very old/plain key format.
        return payload.strip()


_fernets: dict[str, Fernet] = {}


def _fernet() -> Fernet:
    cache_key = str(KEY_PATH)
    cached = _fernets.get(cache_key)
    if cached is not None:
        return cached
    key = _load_key()
    try:
        fernet = Fernet(key)
    except (ValueError, TypeError) as exc:
        raise EncryptionError("本地密钥文件损坏，无法读取已保存的邮箱凭据。") from exc
    _fernets[cache_key] = fernet
    return fernet


def encrypt_json(data: dict[str, Any]) -> str:
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return _fernet().encrypt(raw).decode("ascii")


def decrypt_json(token: str) -> dict[str, Any]:
    try:
        raw = _fernet().decrypt(token.encode("ascii"))
    except (InvalidToken, UnicodeEncodeError, ValueError) as exc:
        raise EncryptionError("无法解密邮箱凭据，数据可能已被移动或损坏。") from exc
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EncryptionError("邮箱凭据格式异常，无法读取。") from exc
    if not isinstance(value, dict):
        raise EncryptionError("邮箱凭据格式异常，无法读取。")
    return value


def encrypt_text(value: str) -> str:
    return _fernet().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_text(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except (InvalidToken, UnicodeEncodeError, ValueError) as exc:
        raise EncryptionError("无法解密本地保存的设置。") from exc


def reset_cache() -> None:
    """Only used by tests after switching data directories."""
    _fernets.clear()
