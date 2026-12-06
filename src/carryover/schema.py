"""The target's shape: one set of fields per entity, whatever the source called them.

mapping.yml maps source columns onto these names. Survivorship, the plan, every target and the report all work in
these terms, so a new source is a mapping change, never a code change.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Literal

Entity = Literal["contacts", "deals", "notes"]
ENTITIES: tuple[Entity, ...] = ("contacts", "deals", "notes")

CONTACT_FIELDS = (
    "first_name",
    "last_name",
    "email",
    "phone",
    "mobile",
    "company",
    "title",
    "city",
    "region",
    "country",
    "lifecycle_stage",
    "lead_source",
    "owner",
    "created_at",
    "updated_at",
)
# Filled by survivorship from the values that lost: nothing a source knew about a person is dropped.
CONTACT_EXTRA = ("additional_emails", "additional_phones")

DEAL_FIELDS = (
    "title",
    "amount",
    "currency",
    "pipeline",
    "stage",
    "status",
    "owner",
    "close_date",
    "won_at",
    "lost_reason",
    "created_at",
    "updated_at",
)
NOTE_FIELDS = ("body", "author", "created_at")

FIELDS: dict[Entity, tuple[str, ...]] = {"contacts": CONTACT_FIELDS, "deals": DEAL_FIELDS, "notes": NOTE_FIELDS}
# Mapped like a field but never stored: a one-column "Name" is split into first_name and last_name when staged.
INPUT_ONLY: dict[Entity, tuple[str, ...]] = {"contacts": ("name",), "deals": (), "notes": ()}

# What a deal or note may point at, and which entity that is.
LINKS: dict[Entity, dict[str, Entity]] = {
    "contacts": {},
    "deals": {"contact": "contacts"},
    "notes": {"contact": "contacts", "deal": "deals"},
}

# Prefixes for target ids, so an id says what it is in logs and diffs.
ID_PREFIX: dict[Entity, str] = {"contacts": "ct_", "deals": "dl_", "notes": "nt_"}

# Field types, for storing values as JSON and reading them back.
DATETIME_FIELDS = {"created_at", "updated_at", "won_at"}
DATE_FIELDS = {"close_date"}
DECIMAL_FIELDS = {"amount"}
LIST_FIELDS = {"additional_emails", "additional_phones", "other_contact_ids"}


def encode(values: dict[str, Any]) -> dict[str, Any]:
    """Values -> JSON-safe: datetimes and dates as ISO strings, amounts as decimal strings (never floats)."""
    out: dict[str, Any] = {}
    for k, v in values.items():
        if isinstance(v, dt.datetime | dt.date):
            out[k] = v.isoformat()
        elif isinstance(v, Decimal):
            out[k] = str(v)
        else:
            out[k] = v
    return out


def decode(values: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in values.items():
        if v is None:
            out[k] = None
        elif k in DATETIME_FIELDS and isinstance(v, str):
            out[k] = dt.datetime.fromisoformat(v)
        elif k in DATE_FIELDS and isinstance(v, str):
            out[k] = dt.date.fromisoformat(v)
        elif k in DECIMAL_FIELDS and isinstance(v, str | int | float):
            out[k] = Decimal(str(v)).quantize(Decimal("0.01"))
        else:
            out[k] = v
    return out


# Columns that hold links to other target records (resolved from source ids when the plan is made).
LINK_COLUMNS: dict[Entity, tuple[str, ...]] = {
    "contacts": (),
    "deals": ("contact_id", "other_contact_ids"),
    "notes": ("contact_id", "deal_id"),
}


def columns(entity: Entity) -> tuple[str, ...]:
    """Every stored column of an entity besides its id."""
    extra = CONTACT_EXTRA if entity == "contacts" else ()
    return FIELDS[entity] + extra + LINK_COLUMNS[entity]
