"""Canonical email identity helpers shared by account creation and login."""
from __future__ import annotations

import re


def normalize_email(email: object) -> str:
    """Return Cramspace's canonical email key (trimmed and case-folded)."""
    return str(email).strip().casefold()


def legacy_email_match(email: object) -> dict:
    """Match legacy `email` fields case-insensitively without regex injection."""
    return {"email": {"$regex": f"^{re.escape(normalize_email(email))}$", "$options": "i"}}
