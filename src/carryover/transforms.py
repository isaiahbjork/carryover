"""Field transforms named in mapping.yml. Each takes a value and returns the cleaned value, or raises Invalid with a
reason. An invalid value is dropped from that field and listed in the report; whether the row survives without it
is up to the `required` rules."""

from __future__ import annotations

import datetime as dt
import html
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import phonenumbers

from carryover.config import ConfigError, TransformSpec, suggest


class Invalid(ValueError):
    """The value can't be used; the message says why, for the report."""


@dataclass
class Ctx:
    """What a transform may look at besides its own value: the row's other fields so far, and the named maps."""

    values: dict[str, Any] = field(default_factory=dict)
    maps: dict[str, dict[str, str]] = field(default_factory=dict)


Fn = Callable[[Any, Any, Ctx], Any]
REGISTRY: dict[str, Fn] = {}


def transform(name: str) -> Callable[[Fn], Fn]:
    def deco(fn: Fn) -> Fn:
        REGISTRY[name] = fn
        return fn

    return deco


def blank(v: Any) -> bool:
    return v is None or (isinstance(v, str) and v.strip() == "")


@transform("trim")
def trim(v: Any, _arg: Any, _ctx: Ctx) -> Any:
    if not isinstance(v, str):
        return v
    v = re.sub(r"\s+", " ", v).strip()
    return v or None


@transform("lower")
def lower(v: Any, _arg: Any, _ctx: Ctx) -> Any:
    return v.lower() if isinstance(v, str) else v


MOJIBAKE = re.compile(r"[ÃÂãâ][\u0080-\u00bf\u2018-\u203a\u0152-\u0178]|Ã.", re.IGNORECASE)


@transform("fix_encoding")
def fix_encoding(v: Any, _arg: Any, _ctx: Ctx) -> Any:
    """Undo UTF-8 text that was read as Windows-1252 somewhere upstream ('JosÃ©' -> 'José')."""
    if not isinstance(v, str) or not MOJIBAKE.search(v):
        return v
    # A garbled name that was later lowercased ('lã³pez') repairs once its lead byte is upper case again.
    for candidate in (v, re.sub("[ãâ](?=[\u0080-\u00bf\u2018-\u203a])", lambda m: m.group(0).upper(), v)):
        try:
            return candidate.encode("cp1252").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            continue
    return v


def _cap(word: str) -> str:
    if not word:
        return word
    w = word[0].upper() + word[1:].lower()
    if re.match(r"^(Mc|Mac)[a-z]{3,}$", w) and not w.startswith("Mack"):
        k = 2 if w.startswith("Mc") else 3
        w = w[:k] + w[k].upper() + w[k + 1 :]
    return w


@transform("name_case")
def name_case(v: Any, _arg: Any, _ctx: Ctx) -> Any:
    """Fix names typed in all caps or all lowercase; leave mixed case alone (it was typed on purpose: 'DeShawn')."""
    if not isinstance(v, str) or not v:
        return v
    if v != v.upper() and v != v.lower():
        return v
    return re.sub(r"[^\s\-']+", lambda m: _cap(m.group(0)), v)


PLACEHOLDERS = {"", "n/a", "na", "none", "null", "-", "--", "unknown", "noemail", "no email", "?"}
EMAIL_RE = re.compile(r"^[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9-]+)*\.[a-z]{2,}$")
# Misspellings of the big free-mail domains seen in hand-typed lists. Anything else is left as typed.
DOMAIN_FIXES = {
    "gmial.com": "gmail.com",
    "gmal.com": "gmail.com",
    "gmail.con": "gmail.com",
    "gnail.com": "gmail.com",
    "gmail.co": "gmail.com",
    "yaho.com": "yahoo.com",
    "yahoo.con": "yahoo.com",
    "hotmial.com": "hotmail.com",
    "hotmail.co": "hotmail.com",
    "outlok.com": "outlook.com",
    "iclod.com": "icloud.com",
}


@transform("email")
def email(v: Any, _arg: Any, _ctx: Ctx) -> Any:
    """Lowercase and trim; placeholders become empty; known free-mail domain typos are corrected; anything that still
    isn't an address is dropped. Plus tags stay: they're part of the address as given (matching ignores them)."""
    if blank(v):
        return None
    s = str(v).strip().lower().removeprefix("mailto:").strip("<> ")
    if s in PLACEHOLDERS:
        return None
    local, _, domain = s.rpartition("@")
    s = f"{local}@{DOMAIN_FIXES.get(domain, domain)}"
    if not EMAIL_RE.match(s):
        raise Invalid(f"'{v}' is not an email address")
    return s


SCIENTIFIC = re.compile(r"^\d(\.\d+)?E\+\d+$", re.I)


@transform("phone")
def phone(v: Any, arg: Any, ctx: Ctx) -> Any:
    """To E.164, read in the row's country. An extension is kept RFC 3966 style: +13035550123;ext=12."""
    if blank(v):
        return None
    if isinstance(v, float):
        if v != int(v):
            raise Invalid(f"{v} is a number with decimals, not a phone number")
        v = int(v)
    s = str(v).strip()
    if SCIENTIFIC.match(s):
        raise Invalid(f"'{s}' was shortened by a spreadsheet (scientific notation); the last digits are gone")
    opts = arg if isinstance(arg, dict) else {}
    region = str(ctx.values.get(opts.get("region_from", "")) or opts.get("default", "US"))
    # A source with no country column can still hold national numbers from abroad: try these regions next.
    fallback = opts.get("fallback") or []
    regions = [region] + [r for r in ([fallback] if isinstance(fallback, str) else fallback) if r != region]
    n = None
    for r in regions:
        try:
            n = phonenumbers.parse(s, r)
        except phonenumbers.NumberParseException:
            raise Invalid(f"'{s}' is not a phone number") from None
        if phonenumbers.is_possible_number(n):
            break
        n = None
    if n is None:
        raise Invalid(f"'{s}' has the wrong number of digits for {'/'.join(regions)}")
    out = phonenumbers.format_number(n, phonenumbers.PhoneNumberFormat.E164)
    return f"{out};ext={n.extension}" if n.extension else out


DATE_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M:%SZ",
    "%Y-%m-%d",
    "%m/%d/%Y %H:%M",
    "%m/%d/%Y",
    "%m/%d/%y",
)


@transform("datetime")
def datetime_(v: Any, _arg: Any, _ctx: Ctx) -> Any:
    """Several export formats, US month-first for slashed dates. Spreadsheet dates arrive as datetimes already."""
    if blank(v):
        return None
    if isinstance(v, dt.datetime):
        return v
    if isinstance(v, dt.date):
        return dt.datetime(v.year, v.month, v.day)
    s = str(v).strip()
    for f in DATE_FORMATS:
        try:
            return dt.datetime.strptime(s, f)
        except ValueError:
            continue
    raise Invalid(f"'{s}' is not a date this mapping knows how to read")


@transform("date")
def date(v: Any, arg: Any, ctx: Ctx) -> Any:
    d = datetime_(v, arg, ctx)
    return d.date() if d else None


CURRENCY_MARKS = re.compile(r"USD|CAD|GBP|EUR|US\$|C\$|[$£€]")


@transform("money")
def money(v: Any, arg: Any, _ctx: Ctx) -> Any:
    """A decimal amount with two places. Currency symbols and codes are removed.

    Separators are read strictly, because a wrong guess here is a wrong total that still ties out: thousands separators
    must sit every three digits, and a value that only makes sense with a decimal comma ('1.234,56', '12,5') is listed
    as unreadable, not read as 1.23 or 125. Three digits after the point ('12.400') could be either, so it's refused
    too. Exports that write a decimal comma use {money: {decimal: ","}}."""
    if blank(v):
        return None
    if isinstance(v, int | float | Decimal) and not isinstance(v, bool):  # spreadsheet cells arrive typed
        d = Decimal(str(v))
        q = d.quantize(Decimal("0.01"))
        if isinstance(v, float) and abs(d - q) < Decimal("0.000001"):
            return q  # float noise from a formula: 1349.9999999999998
    else:
        dec = arg.get("decimal", ".") if isinstance(arg, dict) else "."
        group = "," if dec == "." else "."
        s = re.sub(r"[\s\u00a0\u202f']+", " ", CURRENCY_MARKS.sub("", str(v))).strip()
        g, d_ = re.escape(group), re.escape(dec)
        m = re.fullmatch(rf"-?\s?(\d{{1,3}}(?:(?:{g}|\s)\d{{3}})+|\d+)(?:{d_}(\d+))?", s)
        hint = '; for a decimal comma, set money: {decimal: ","}' if dec == "." else ""
        if not m:
            hint = hint if "," in s else ""
            raise Invalid(f"'{v}' is not an amount read with \"{dec}\" as the decimal point{hint}")
        if m.group(2) is not None and len(m.group(2)) == 3:
            raise Invalid(f"'{v}' could be a decimal or thousands; three digits after \"{dec}\" are not read{hint}")
        d = Decimal(re.sub(rf"{g}|\s", "", s).replace(dec, "."))
    if not d.is_finite():
        raise Invalid(f"'{v}' is not an amount")
    q = d.quantize(Decimal("0.01"))
    if q != d:
        raise Invalid(f"'{v}' has more than two decimal places")
    return q


COUNTRIES = {
    "us": "US",
    "usa": "US",
    "united states": "US",
    "united states of america": "US",
    "u.s.": "US",
    "u.s.a.": "US",
    "ca": "CA",
    "can": "CA",
    "canada": "CA",
    "gb": "GB",
    "uk": "GB",
    "united kingdom": "GB",
    "great britain": "GB",
    "england": "GB",
}


@transform("country")
def country(v: Any, _arg: Any, _ctx: Ctx) -> Any:
    """Country names and codes to ISO 3166 alpha-2."""
    if blank(v):
        return None
    code = COUNTRIES.get(str(v).strip().lower())
    if code is None:
        raise Invalid(f"'{v}' is not a country this mapping knows")
    return code


@transform("html_text")
def html_text(v: Any, _arg: Any, _ctx: Ctx) -> Any:
    """Note bodies exported as HTML: line breaks kept, tags dropped, entities decoded."""
    if blank(v):
        return None
    s = re.sub(r"<br\s*/?>|</p>|</div>", "\n", str(v), flags=re.I)
    s = html.unescape(re.sub(r"<[^>]+>", "", s))
    s = "\n".join(line.strip() for line in s.splitlines())
    return re.sub(r"\n{2,}", "\n", s).strip() or None


@transform("map")
def map_(v: Any, arg: Any, ctx: Ctx) -> Any:
    """Look the value up in a named map from mapping.yml. A value with no entry is invalid, never passed through."""
    if blank(v):
        return None
    table = ctx.maps[str(arg)]
    key = str(v).strip()
    if key in table:
        return table[key]
    folded = {k.lower(): val for k, val in table.items()}
    if key.lower() in folded:
        return folded[key.lower()]
    raise Invalid(f"'{key}' has no entry in maps.{arg}")


def resolve(spec: TransformSpec) -> tuple[str, Fn, Any]:
    if isinstance(spec, str):
        name, arg = spec, None
    elif len(spec) == 1:
        name, arg = next(iter(spec.items()))
    else:
        raise ConfigError(f"a transform is a name or a one-key mapping, got {spec}")
    if name not in REGISTRY:
        raise ConfigError(f"unknown transform '{name}'.{suggest(name, list(REGISTRY))} Known: {', '.join(REGISTRY)}.")
    return name, REGISTRY[name], arg


PHONE_OPTIONS = ("default", "fallback", "region_from")


def problems(spec: TransformSpec, fields: list[str]) -> list[str]:
    """What's wrong with one transform in mapping.yml, found at load rather than halfway through staging: an unknown
    name, an option the transform doesn't have, or a value it can't use."""
    try:
        name, _, arg = resolve(spec)
    except ConfigError as e:
        return [str(e)]
    out: list[str] = []
    if name == "phone":
        if arg is None:
            return out
        if not isinstance(arg, dict):
            return [f"phone takes options {{{', '.join(PHONE_OPTIONS)}}}, got {arg!r}"]
        for k in arg:
            if k not in PHONE_OPTIONS:
                out.append(f"phone has no option '{k}'.{suggest(str(k), PHONE_OPTIONS)}")
        fallback = arg.get("fallback") or []
        for r in ([arg["default"]] if "default" in arg else []) + (
            fallback if isinstance(fallback, list) else [fallback]
        ):
            if str(r) not in phonenumbers.SUPPORTED_REGIONS:
                out.append(f"phone: '{r}' is not a region code (two letters, like US, GB or CA)")
        rf = arg.get("region_from")
        if rf is not None and rf not in fields:
            out.append(f"phone: region_from '{rf}' is not a field of this entity.{suggest(str(rf), fields)}")
    elif name == "money":
        if arg is not None and (
            not isinstance(arg, dict) or set(arg) != {"decimal"} or arg["decimal"] not in (".", ",")
        ):
            out.append(f'money takes {{decimal: "."}} or {{decimal: ","}}, got {arg!r}')
    elif name != "map" and arg is not None:
        out.append(f"{name} takes no options, got {arg!r}")
    return out


def depends_on(specs: list[TransformSpec]) -> set[str]:
    """Fields a chain reads from the row (phone's region_from), so staging can compute those first."""
    out = set()
    for s in specs:
        if isinstance(s, dict):
            for arg in s.values():
                if isinstance(arg, dict) and "region_from" in arg:
                    out.add(str(arg["region_from"]))
    return out


def split_name(full: str) -> tuple[str | None, str | None]:
    """'Last, First' or 'First Middle Last'. A name typed last-first without a comma can't be told apart here;
    matching compares both orders instead."""
    full = re.sub(r"\s+", " ", full).strip()
    if not full:
        return None, None
    if "," in full:
        last, _, first = full.partition(",")
        return first.strip() or None, last.strip() or None
    parts = full.split(" ")
    if len(parts) == 1:
        return parts[0], None
    return " ".join(parts[:-1]), parts[-1]


def fold(s: str) -> str:
    """Lowercase, accents removed: for comparing, never for storing."""
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
