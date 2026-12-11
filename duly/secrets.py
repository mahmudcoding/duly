"""Logins and tokens, kept in the macOS Keychain (service "Duly"), never in the project folder."""

from __future__ import annotations

import json

import keyring
from keyring.errors import PasswordDeleteError

SERVICE = "Duly"


def get(name: str) -> str | None:
    return keyring.get_password(SERVICE, name)


def put(name: str, value: str) -> None:
    keyring.set_password(SERVICE, name, value)


def delete(name: str) -> None:
    try:
        keyring.delete_password(SERVICE, name)
    except PasswordDeleteError:
        pass


def get_json(name: str) -> dict | None:
    value = get(name)
    return json.loads(value) if value else None


def put_json(name: str, value: dict) -> None:
    put(name, json.dumps(value))
