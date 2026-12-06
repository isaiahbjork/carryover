"""Match keys: the form of an email, phone or company name used to compare records. Stored values keep their own
form; these only decide what counts as the same."""

from __future__ import annotations

import re

from carryover.transforms import fold

FREE_MAIL = {
    "gmail.com",
    "googlemail.com",
    "yahoo.com",
    "hotmail.com",
    "outlook.com",
    "live.com",
    "msn.com",
    "icloud.com",
    "me.com",
    "aol.com",
    "comcast.net",
    "proton.me",
    "protonmail.com",
    "att.net",
    "verizon.net",
}

# Mailboxes a whole team signs up with. The same address on two records doesn't make them one person.
ROLE_LOCALS = {
    "info",
    "office",
    "admin",
    "orders",
    "order",
    "purchasing",
    "accounts",
    "accounting",
    "ap",
    "billing",
    "sales",
    "hello",
    "contact",
    "team",
    "support",
    "frontdesk",
    "reception",
    "facilities",
    "ops",
    "operations",
    "hr",
    "jobs",
    "marketing",
    "service",
    "help",
    "mail",
    "enquiries",
    "inquiries",
}


def email_key(email: str | None) -> str | None:
    """jane.doe+webinar@GMail.com -> janedoe@gmail.com: plus tags dropped everywhere, dots dropped where Gmail
    ignores them."""
    if not email or "@" not in email:
        return None
    local, _, domain = email.lower().rpartition("@")
    local = local.split("+", 1)[0]
    if domain in ("gmail.com", "googlemail.com"):
        local, domain = local.replace(".", ""), "gmail.com"
    return f"{local}@{domain}" if local else None


def is_role(email: str | None) -> bool:
    if not email:
        return False
    local = email.lower().rpartition("@")[0].split("+", 1)[0]
    return local in ROLE_LOCALS


def email_domain(email: str | None) -> str | None:
    return email.lower().rpartition("@")[2] if email and "@" in email else None


def phone_key(phone: str | None) -> str | None:
    """E.164 without an extension: '+13035550123;ext=12' -> '+13035550123'."""
    return phone.split(";", 1)[0] if phone else None


_LEGAL = r"\b(incorporated|inc|llc|l\.l\.c|ltd|limited|co|corp|corporation|company|group|plc|gmbh|the)\b"


def company_key(name: str | None) -> str | None:
    """'Romero Salon & Spa, Inc.' -> 'romero salon and spa'."""
    if not name:
        return None
    s = fold(name).replace("&", " and ")
    s = re.sub(r"[.,'\"()]", " ", s)
    s = re.sub(_LEGAL, " ", s)
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s or None
