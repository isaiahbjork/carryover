"""Generates the sample exports: one B2B supplier's contacts, deals and notes, spread over three systems.

Larkspur Supply Co. (invented) sells packaging and janitorial supplies to restaurants, clinics, property managers
and warehouses. Marketing ran HubSpot, sales ran Pipedrive, and the trade-show team kept a spreadsheet. The same
customer often lives in two or three of them, typed differently each time. Every row carries the id of the person
it really is (truth.csv), so dedupe can be scored, and the differences planted between a person's rows are tagged.

Run: carryover sample [--out data/sample]. A test regenerates the data and compares it with the committed files.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import random
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from carryover.sample import names as N

SEED = 20261201
EXPORT_DAY1 = dt.datetime(2026, 12, 1, 6, 0)
EXPORT_DAY2 = dt.datetime(2026, 12, 4, 6, 0)
START = dt.datetime(2021, 3, 1)


def _zipf(n: int, s: float = 0.85) -> list[float]:
    return [1 / (i + 1) ** s for i in range(n)]


FIRST_W = _zipf(len(N.FIRST))
LAST_W = _zipf(len(N.LAST), 0.7)


def mailbox(email: str) -> str:
    """The mailbox an address delivers to: Gmail ignores dots, and plus tags reach the same inbox. Two people never
    share one."""
    local, _, dom = email.lower().partition("@")
    local = local.split("+", 1)[0]
    return f"{local.replace('.', '')}@{dom}" if dom == "gmail.com" else f"{local}@{dom}"


FORMAL = {nick: formal for formal, nicks in N.NICKNAMES.items() for nick in nicks}


def slug(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", s.lower())


@dataclass
class Company:
    id: int
    core: str
    legal: str
    domain: str
    pattern: str
    city: str
    region: str
    country: str
    area: str
    main_line: str
    uses_free_mail: bool


@dataclass
class Person:
    id: str
    first: str
    last: str
    company: Company
    title: str
    email: str
    mobile: str | None
    created: dt.datetime
    old_company: Company | None = None  # job changers: where they worked before
    old_email: str | None = None
    old_last: str | None = None  # name changers: the surname on their older records
    keeps_mobile: bool = True  # job changers: does the old record share the mobile number?
    role_email: str | None = None  # a shared mailbox this person sometimes signs up with
    alt_email: str | None = None  # a second address (personal where the CRM has work, or the reverse)


@dataclass
class Row:
    source: str
    source_id: str
    person: Person | None
    values: dict[str, object]
    created: dt.datetime
    modified: dt.datetime
    tags: list[str] = field(default_factory=list)


class Phones:
    """Hands out numbers from 555-0100..0199 in each area code (reserved for fiction), never the same one twice."""

    def __init__(self, rng: random.Random):
        self.rng = rng
        self.used: set[str] = set()

    def new(self, country: str, area: str) -> str:
        """A number in the company's area code; once that fills up, another area code in the same country (mobile
        numbers travel with people, so that's realistic)."""
        if country == "GB":
            pool = [f"+44207946{n:04d}" for n in range(1000)]
        else:
            pool = [f"+1{area}5550{n}" for n in range(100, 200)]
        free = [e for e in pool if e not in self.used]
        if not free:
            areas = sorted({a for _c, _r, ctry, codes, _w in N.PLACES if ctry == country for a in codes})
            free = [f"+1{a}5550{n}" for a in areas for n in range(100, 200) if f"+1{a}5550{n}" not in self.used]
        if not free:
            raise RuntimeError(f"ran out of numbers in {country}")
        e164 = self.rng.choice(free)
        self.used.add(e164)
        return e164


def fmt_phone(rng: random.Random, e164: str, ext: str | None = None) -> str:
    if e164.startswith("+44"):
        n = e164[3:]
        out = rng.choice(
            [f"+44 {n[:2]} {n[2:6]} {n[6:]}", f"0{n[:2]} {n[2:6]} {n[6:]}", f"+44 (0){n[:2]} {n[2:6]} {n[6:]}"]
        )
    else:
        a, e, n = e164[2:5], e164[5:8], e164[8:]
        out = rng.choices(
            [
                f"({a}) {e}-{n}",
                f"{a}-{e}-{n}",
                f"{a}.{e}.{n}",
                f"{a}{e}{n}",
                f"+1 {a} {e} {n}",
                f"+1 ({a}) {e}-{n}",
                f"1-{a}-{e}-{n}",
                f"+1{a}{e}{n}",
            ],
            [8, 8, 3, 3, 3, 2, 2, 2],
        )[0]
    if ext:
        out += rng.choice([f" x{ext}", f" ext. {ext}", f" ext {ext}"])
    return out


KEYBOARD = dict(zip("qwertyuiopasdfghjklzxcvbnm", "wqreytioiosafdhgkjkxzvcnbn", strict=True))  # a neighboring key


def typo(rng: random.Random, s: str) -> str:
    letters = [i for i, c in enumerate(s) if c.isalpha()]
    if len(letters) < 4:
        return s
    i = rng.choice(letters[1:-1])
    kind = rng.choice(["swap", "drop", "double", "near"])
    if kind == "swap" and i + 1 < len(s) and s[i + 1].isalpha():
        return s[:i] + s[i + 1] + s[i] + s[i + 2 :]
    if kind == "drop":
        return s[:i] + s[i + 1 :]
    if kind == "double":
        return s[:i] + s[i] + s[i:]
    c = s[i]
    near = KEYBOARD.get(c.lower(), c)
    return s[:i] + (near.upper() if c.isupper() else near) + s[i + 1 :]


def mojibake(s: str) -> str:
    return s.encode("utf-8").decode("cp1252", errors="replace")


def strip_accents(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()


ACCENTED = {
    "Jose": "José",
    "Lucia": "Lucía",
    "Andres": "Andrés",
    "Sofia": "Sofía",
    "Ramirez": "Ramírez",
    "Hernandez": "Hernández",
    "Lopez": "López",
    "Gonzalez": "González",
    "Perez": "Pérez",
    "Martinez": "Martínez",
    "Sanchez": "Sánchez",
    "Gomez": "Gómez",
    "Munoz": "Muñoz",
    "Pena": "Peña",
    "Jimenez": "Jiménez",
    "Alvarez": "Álvarez",
    "Fernandez": "Fernández",
    "Ines": "Inés",
    "Dubois": "Dubois",
    "Lefebvre": "Lefèbvre",
    "Wojcik": "Wójcik",
    "Wisniewski": "Wiśniewski",
    "Lindqvist": "Lindqvist",
    "Johansson": "Johansson",
    "Muller": "Müller",
    "Elena": "Elena",
}

DOMAIN_TYPOS = {
    "gmail.com": ["gmial.com", "gmal.com", "gmail.con", "gnail.com"],
    "yahoo.com": ["yaho.com", "yahoo.con"],
    "hotmail.com": ["hotmial.com", "hotmail.co"],
    "outlook.com": ["outlok.com"],
    "icloud.com": ["iclod.com"],
}


class Generator:
    def __init__(self, seed: int = SEED):
        self.rng = random.Random(seed)
        self.phones = Phones(self.rng)
        self.companies: list[Company] = []
        self.people: list[Person] = []
        self.taken: set[str] = set()  # every address handed out, so two people never share one by accident

    # ---- the world ------------------------------------------------------------------------------------------

    def when(self, lo: dt.datetime, hi: dt.datetime) -> dt.datetime:
        span = int((hi - lo).total_seconds())
        t = lo + dt.timedelta(seconds=self.rng.randint(0, max(span, 1)))
        # Business hours, mostly.
        return t.replace(
            hour=self.rng.choice([8, 9, 9, 10, 10, 11, 13, 14, 14, 15, 16, 17]), second=self.rng.randint(0, 59)
        )

    def make_companies(self, n: int) -> None:
        rng = self.rng
        seen: set[str] = set()
        place_w = [p[4] for p in N.PLACES]
        while len(self.companies) < n:
            ind, _kind = rng.choice(N.INDUSTRIES)
            style = rng.random()
            if style < 0.4:
                stem = rng.choices(N.LAST, LAST_W)[0]
            elif style < 0.8:
                stem = rng.choice(N.PLACE_WORDS)
            else:
                a, b = rng.sample(N.PLACE_WORDS, 2)
                stem = f"{a} {b}"
            core = f"{stem} {ind}"
            if core in seen:
                continue
            seen.add(core)
            legal = core + rng.choice(N.LEGAL_SUFFIXES)
            city, region, country, areas, _w = rng.choices(N.PLACES, place_w)[0]
            area = rng.choice(areas)
            words = [w for w in re.split(r"[\s&]+", core) if w]
            d = rng.random()
            if d < 0.55:
                base = slug(core)
            elif d < 0.75:
                base = slug(words[0]) + slug(words[-1])
            elif d < 0.9:
                base = "-".join(slug(w) for w in words)
            else:
                base = "".join(w[0] for w in words).lower() + slug(words[-1])
            tld = rng.choices([".com", ".net", ".co", ".us"], [20, 3, 2, 1])[0]
            if country == "CA":
                tld = rng.choice([".ca", ".com"])
            elif country == "GB":
                tld = ".co.uk"
            domain = base + tld
            self.companies.append(
                Company(
                    id=len(self.companies) + 1,
                    core=core,
                    legal=legal,
                    domain=domain,
                    pattern=rng.choices(["first.last", "flast", "first", "firstl", "first_last"], [9, 7, 4, 2, 1])[0],
                    city=city,
                    region=region,
                    country=country,
                    area=area,
                    main_line=self.phones.new(country, area),
                    uses_free_mail=rng.random() < 0.18,
                )
            )

    def work_email(self, co: Company, first: str, last: str, taken: set[str]) -> str:
        f, s = slug(first), slug(last)
        local = {
            "first.last": f"{f}.{s}",
            "flast": f"{f[:1]}{s}",
            "first": f,
            "firstl": f"{f}{s[:1]}",
            "first_last": f"{f}_{s}",
        }[co.pattern]
        email, k = f"{local}@{co.domain}", 2
        while mailbox(email) in taken:
            email, k = f"{local}{k}@{co.domain}", k + 1
        taken.add(mailbox(email))
        return email

    def free_email(self, first: str, last: str, taken: set[str]) -> str:
        rng = self.rng
        dom = rng.choices([d for d, _ in N.FREE_MAIL], [w for _, w in N.FREE_MAIL])[0]
        f, s = slug(first), slug(last)
        for _ in range(50):
            local = rng.choice(
                [
                    f"{f}.{s}",
                    f"{f}{s}",
                    f"{f[:1]}{s}",
                    f"{f}{s}{rng.randint(1, 99)}",
                    f"{f}.{s}{rng.randint(60, 99)}",
                    f"{s}.{f}",
                    f"{f}_{s}",
                ]
            )
            email = f"{local}@{dom}"
            if mailbox(email) not in taken:
                taken.add(mailbox(email))
                return email
        raise RuntimeError("no free address")

    def pick_name(self) -> tuple[str, str]:
        first = self.rng.choices(N.FIRST, FIRST_W)[0]
        last = self.rng.choices(N.LAST, LAST_W)[0]
        if self.rng.random() < 0.6:
            first = ACCENTED.get(first, first)
            last = ACCENTED.get(last, last)
        return first, last

    def make_people(self) -> None:
        rng = self.rng
        taken = self.taken
        titles, title_w = zip(*N.JOB_TITLES, strict=True)
        for co in self.companies:
            size = min(1 + int(rng.expovariate(0.42)), 14)
            names_here: set[tuple[str, str]] = set()
            for _ in range(size):
                first, last = self.pick_name()
                # No two people at one company share a name, nicknames included (Bobby and Robert Smith).
                who = (FORMAL.get(strip_accents(first), strip_accents(first)), strip_accents(last))
                if who in names_here:
                    continue
                names_here.add(who)
                email = (
                    self.free_email(first, last, taken)
                    if co.uses_free_mail
                    else self.work_email(co, first, last, taken)
                )
                p = Person(
                    id=f"P{len(self.people) + 1:05d}",
                    first=first,
                    last=last,
                    company=co,
                    title=rng.choices(titles, title_w)[0],
                    email=email,
                    mobile=self.phones.new(co.country, co.area) if rng.random() < 0.68 else None,
                    created=self.when(START, EXPORT_DAY1 - dt.timedelta(days=20)),
                )
                self.people.append(p)
        # Job changers: their older records sit at another company, with that company's address.
        for p in rng.sample(self.people, 110):
            old = rng.choice(self.companies)
            if old is p.company or old.country != p.company.country:
                continue
            p.old_company = old
            p.old_email = (
                self.work_email(old, p.first, p.last, taken)
                if not old.uses_free_mail
                else self.free_email(p.first, p.last, taken)
            )
            p.keeps_mobile = p.mobile is not None and rng.random() < 0.55
        # Name changers: older records carry a previous surname; the mailbox or phone stays the same.
        for p in rng.sample([q for q in self.people if q.old_company is None], 30):
            p.old_last = rng.choices(N.LAST, LAST_W)[0]
            if p.old_last == p.last:
                p.old_last = None
        # Shared mailboxes: some companies have two or three people who sign up with purchasing@ or orders@.
        by_co: dict[int, list[Person]] = defaultdict(list)
        for p in self.people:
            by_co[p.company.id].append(p)
        multi = [c for c in self.companies if len(by_co[c.id]) >= 2 and not c.uses_free_mail]
        for co in rng.sample(multi, 55):
            local = rng.choice(N.ROLE_LOCALS)
            for p in rng.sample(by_co[co.id], min(len(by_co[co.id]), rng.choice([2, 2, 3]))):
                p.role_email = f"{local}@{co.domain}"

    # ---- rows -----------------------------------------------------------------------------------------------

    def render_name(self, p: Person, row: Row, source: str, older: bool, heavy: bool) -> tuple[str, str]:
        rng = self.rng
        first, last = p.first, (p.old_last if older and p.old_last else p.last)
        if older and p.old_last:
            row.tags.append("name_change")
        nick = N.NICKNAMES.get(strip_accents(first))
        if nick and rng.random() < {"pipedrive": 0.35, "hubspot": 0.12, "tradeshow": 0.25}[source] + (
            0.15 if heavy else 0
        ):
            first = rng.choice(nick)
            row.tags.append("nickname")
        if any(ord(c) > 127 for c in first + last):
            r = rng.random()
            if r < {"tradeshow": 0.7, "pipedrive": 0.35, "hubspot": 0.3}[source]:
                first, last = strip_accents(first), strip_accents(last)
                row.tags.append("accent_dropped")
            elif source == "hubspot" and r < 0.45:
                first, last = mojibake(first), mojibake(last)
                row.tags.append("mojibake")
        if rng.random() < (0.05 if heavy else 0.018):
            if rng.random() < 0.7:
                last = typo(rng, last)
            else:
                first = typo(rng, first)
            row.tags.append("name_typo")
        caps = rng.random()
        if caps < {"tradeshow": 0.35, "hubspot": 0.06, "pipedrive": 0.01}[source]:
            first, last = first.upper(), last.upper()
            row.tags.append("case")
        elif caps < {"tradeshow": 0.38, "hubspot": 0.12, "pipedrive": 0.02}[source]:
            first, last = first.lower(), last.lower()
            row.tags.append("case")
        if rng.random() < 0.04:
            first = first + " "
        return first, last

    def render_email(self, p: Person, row: Row, source: str, older: bool, heavy: bool) -> str:
        rng = self.rng
        email = p.old_email if (older and p.old_email) else p.email
        if older and p.old_email:
            row.tags.append("job_change")
        if p.role_email and source == "hubspot" and rng.random() < 0.6:
            email = p.role_email
            row.tags.append("role_mailbox")
        elif not (older and p.old_email) and rng.random() < (0.25 if heavy else 0.08):
            # The other address: a personal one where the CRM had a work one, or the reverse.
            if p.alt_email is None:
                p.alt_email = self.free_email(p.first, p.last, self.taken)
            email = p.alt_email
            row.tags.append("other_email")
        local, dom = email.split("@")
        r = rng.random()
        if source == "hubspot" and r < (0.12 if heavy else 0.035):
            local = f"{local}+{rng.choice(['webinar', 'promo', 'samples', 'news', 'catalog', '2024', 'hs'])}"
            row.tags.append("plus_address")
        elif dom == "gmail.com" and r < 0.08:
            bare = local.replace(".", "")
            local = bare if "." in local else (bare[: len(bare) // 2] + "." + bare[len(bare) // 2 :])
            row.tags.append("gmail_dots")
        if dom in DOMAIN_TYPOS and rng.random() < {"tradeshow": 0.08, "hubspot": 0.015, "pipedrive": 0.01}[source]:
            dom = rng.choice(DOMAIN_TYPOS[dom])
            row.tags.append("domain_typo")
        elif rng.random() < (0.02 if source == "tradeshow" else 0.004):
            local = typo(rng, local)
            row.tags.append("email_typo")
        email = f"{local}@{dom}"
        if rng.random() < {"tradeshow": 0.25, "hubspot": 0.05, "pipedrive": 0.03}[source]:
            email = email[0].upper() + email[1:] if rng.random() < 0.5 else email.title()
            row.tags.append("case")
        return email

    def render_phone(self, p: Person, row: Row, source: str, older: bool) -> tuple[str | None, str | None]:
        """Returns (main or work phone, mobile)."""
        rng = self.rng
        co = p.old_company if (older and p.old_company) else p.company
        mobile = p.mobile if not (older and p.old_company and not p.keeps_mobile) else None
        ext = str(rng.randint(100, 499)) if rng.random() < 0.3 else None
        work = mobile_out = None
        if source == "pipedrive":
            # Reps often type the switchboard for everyone at a customer.
            if rng.random() < 0.45 or mobile is None:
                work = fmt_phone(rng, co.main_line, ext)
                row.tags.append("main_line")
            if mobile and rng.random() < 0.7:
                mobile_out = fmt_phone(rng, mobile)
        elif source == "hubspot":
            if mobile and rng.random() < 0.55:
                mobile_out = fmt_phone(rng, mobile)
            if rng.random() < 0.25:
                work = fmt_phone(rng, co.main_line, ext)
                row.tags.append("main_line")
        else:
            if mobile and rng.random() < 0.8:
                mobile_out = mobile
            elif rng.random() < 0.5:
                mobile_out = co.main_line
                row.tags.append("main_line")
        return work, mobile_out

    def company_name(self, co: Company, source: str) -> str:
        rng = self.rng
        r = rng.random()
        if source == "pipedrive":
            return co.legal if r < 0.8 else co.core
        if r < 0.55:
            name = co.core
        elif r < 0.75:
            name = co.legal
        elif r < 0.85:
            name = co.core.replace("&", "and")
        elif r < 0.92:
            name = co.core.upper() if source == "tradeshow" else co.core.lower()
        else:
            words = co.core.split()
            name = " ".join(words[:-1]) if len(words) > 2 else co.core + " Inc"
        return name

    def rows_for(self, p: Person, source: str, older: bool, heavy: bool, created: dt.datetime) -> Row:
        rng = self.rng
        modified = created + dt.timedelta(days=int(rng.expovariate(1 / 120)), minutes=rng.randint(0, 600))
        if modified >= EXPORT_DAY1 - dt.timedelta(hours=3):
            modified = max(created, EXPORT_DAY1 - dt.timedelta(hours=rng.randint(3, 1500)))
        row = Row(source=source, source_id="", person=p, values={}, created=created, modified=modified)
        first, last = self.render_name(p, row, source, older, heavy)
        email = self.render_email(p, row, source, older, heavy)
        work, mobile = self.render_phone(p, row, source, older)
        co = p.old_company if (older and p.old_company) else p.company
        if rng.random() < {"hubspot": 0.06, "pipedrive": 0.12, "tradeshow": 0.03}[source]:
            email = ""
            row.tags.append("no_email")
        row.values = dict(
            first=first,
            last=last,
            email=email,
            work=work,
            mobile=mobile,
            company=self.company_name(co, source),
            title=p.title if rng.random() < 0.8 else "",
            city=co.city,
            region=co.region,
            country=co.country,
        )
        return row

    def build_rows(self) -> list[Row]:
        rng = self.rng
        rows: list[Row] = []
        for p in self.people:
            srcs = [s for s, pr in (("hubspot", 0.72), ("pipedrive", 0.44), ("tradeshow", 0.16)) if rng.random() < pr]
            if not srcs:
                srcs = ["hubspot"]
            for s in srcs:
                if s == "tradeshow":
                    show, day = rng.choice(
                        [sh for sh in N.SHOWS if dt.datetime.fromisoformat(sh[1]) > p.created - dt.timedelta(days=400)]
                        or N.SHOWS
                    )
                    created = dt.datetime.fromisoformat(day) + dt.timedelta(
                        hours=rng.randint(9, 17), minutes=rng.randint(0, 59)
                    )
                else:
                    created = p.created + dt.timedelta(days=rng.randint(0, 200))
                    created = min(created, EXPORT_DAY1 - dt.timedelta(days=2))
                older = (p.old_company is not None or p.old_last is not None) and (
                    s == "tradeshow" or (s == "hubspot" and rng.random() < 0.6)
                )
                r = self.rows_for(p, s, older, heavy=False, created=created)
                if s == "tradeshow":
                    r.values["show"] = show
                rows.append(r)
                dup_p = {"hubspot": 0.05, "pipedrive": 0.03, "tradeshow": 0.035}[s]
                if rng.random() < dup_p:
                    later = min(created + dt.timedelta(days=rng.randint(1, 500)), EXPORT_DAY1 - dt.timedelta(days=1))
                    d = self.rows_for(p, s, older=False, heavy=True, created=later)
                    d.tags.append("same_source_duplicate")
                    if s == "tradeshow":
                        d.values["show"] = rng.choice(N.SHOWS)[0]
                    rows.append(d)
        return rows

    # ---- ids, deals, notes ----------------------------------------------------------------------------------

    def assign_ids(self, rows: list[Row]) -> None:
        rng = self.rng
        next_id = {"hubspot": 1001, "pipedrive": 1}
        for r in sorted(rows, key=lambda r: (r.created, r.source)):
            if r.source in next_id:
                r.source_id = str(next_id[r.source])
                next_id[r.source] += rng.choice([1, 1, 1, 1, 2, 3])
        self.next_id = next_id

    def internal_rows(self) -> list[Row]:
        """Staff and test records that live in HubSpot and must not move."""
        out = []
        people = [
            ("Test", "Contact", "test@larkspursupply.com"),
            ("Test", "Test", "test+2@larkspursupply.com"),
            ("Maya", "Lindgren", "maya@larkspursupply.com"),
            ("Owen", "Pruitt", "owen.pruitt@larkspursupply.com"),
            ("Jae", "Moon", "jae@larkspursupply.com"),
            ("form", "test", "formtest@larkspursupply.com"),
            ("Zapier", "Test", "zapier-test@larkspursupply.com"),
            ("Rafael", "Ortega", "rafael@larkspursupply.com"),
        ]
        for first, last, email in people:
            c = self.when(START, EXPORT_DAY1 - dt.timedelta(days=30))
            out.append(
                Row(
                    "hubspot",
                    "",
                    None,
                    dict(
                        first=first,
                        last=last,
                        email=email,
                        work=None,
                        mobile=None,
                        company="Larkspur Supply Co.",
                        title="",
                        city="Denver",
                        region="CO",
                        country="US",
                    ),
                    c,
                    c,
                    ["internal"],
                )
            )
        return out

    def deal_value(self) -> str:
        v = min(max(self.rng.lognormvariate(8.2, 1.05), 150), 240_000)
        r = self.rng.random()
        if r < 0.7:
            return f"{round(v, -1):.0f}"
        if r < 0.9:
            return f"{round(v, -2):.0f}"
        return f"{v:.2f}"

    def deal_title(self, co_name: str) -> str:
        rng = self.rng
        thing = rng.choice(N.PRODUCTS)
        return rng.choice(
            [
                f"{co_name} - {thing}",
                f"{co_name}: annual supply",
                f"{thing.capitalize()} contract",
                f"{co_name} - Q{rng.randint(1, 4)} restock",
                f"{co_name} - janitorial program",
                f"{co_name} - {thing} trial",
            ]
        )

    def note_text(self, html: bool) -> str:
        rng = self.rng
        a, b = rng.sample(N.PRODUCTS, 2)
        t = rng.choice(
            [
                f"Called about {a}. Wants case pricing & a sample of {b}.",
                "Left voicemail, will try again Thursday.",
                f"Sent sample kit: {a}, {b}.",
                f"Reorder coming in {rng.choice(['two weeks', 'March', 'Q3', 'after inventory'])}. Prefers delivery before 10am.",
                f"Unhappy with last {a} shipment (late). Credited 5%.",
                f"Asked to switch from {a} to {b}; quote sent.",
                "Moved to net 30 after credit check.",
                f"New buyer starting next month, keep {rng.choice(['me', 'Owen', 'Maya'])} in the loop.",
                f"Visited site. Storage is tight, wants smaller drops of {a}.",
                "Met at the show, follow up with catalog.",
            ]
        )
        if html:
            t = t.replace("&", "&amp;")
            t = f"<p>{t}</p>" if rng.random() < 0.8 else f"<div>{t}<br></div>"
        return t


def ts(d: dt.datetime, seconds: bool = False) -> str:
    return d.strftime("%Y-%m-%d %H:%M:%S" if seconds else "%Y-%m-%d %H:%M")


def write_csv(path: Path, header: list[str], rows: Sequence[Sequence[object]], bom: bool = False) -> None:
    """HubSpot-style files get a byte-order mark and CRLF line endings; the others are plain UTF-8."""
    path.parent.mkdir(parents=True, exist_ok=True)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n" if bom else "\n")
    w.writerow(header)
    for r in rows:
        w.writerow(["" if v is None else v for v in r])
    path.write_bytes(("\ufeff" if bom else "").encode() + buf.getvalue().encode("utf-8"))


def money_close(created: dt.datetime, rng: random.Random) -> dt.date:
    return (created + dt.timedelta(days=rng.randint(14, 160))).date()


COUNTRY_NAMES = {
    "US": ["United States", "United States", "United States", "USA", "US", ""],
    "CA": ["Canada", "Canada", "CA"],
    "GB": ["United Kingdom", "UK"],
}
LIFECYCLE = [
    ("Subscriber", 10),
    ("Lead", 30),
    ("Marketing Qualified Lead", 12),
    ("Sales Qualified Lead", 8),
    ("Opportunity", 6),
    ("Customer", 30),
    ("Other", 2),
]
PD_STAGES = ["Lead In", "Contact Made", "Samples Sent", "Proposal Made", "Negotiations Started"]
HS_STAGES = [
    "Appointment Scheduled",
    "Qualified To Buy",
    "Presentation Scheduled",
    "Decision Maker Bought-In",
    "Contract Sent",
    "Closed Won",
    "Closed Lost",
]
LOST_REASONS = ["Price", "Went with incumbent", "No budget", "Timing", "No response", ""]

HS_CONTACT_COLS = [
    "Record ID",
    "First Name",
    "Last Name",
    "Email",
    "Phone Number",
    "Mobile Phone Number",
    "Company Name",
    "Job Title",
    "City",
    "State/Region",
    "Country/Region",
    "Lifecycle Stage",
    "Contact owner",
    "Create Date",
    "Last Modified Date",
]
PD_PERSON_COLS = [
    "Person - ID",
    "Person - Name",
    "Person - First name",
    "Person - Last name",
    "Person - Organization",
    "Person - Email - Work",
    "Person - Email - Other",
    "Person - Phone - Work",
    "Person - Phone - Mobile",
    "Person - Owner",
    "Person - Label",
    "Person - Person created",
    "Person - Update time",
]
PD_DEAL_COLS = [
    "Deal - ID",
    "Deal - Title",
    "Deal - Value",
    "Deal - Currency",
    "Deal - Pipeline",
    "Deal - Stage",
    "Deal - Status",
    "Deal - Person ID",
    "Deal - Organization",
    "Deal - Owner",
    "Deal - Deal created",
    "Deal - Update time",
    "Deal - Expected close date",
    "Deal - Won time",
    "Deal - Lost reason",
]
PD_NOTE_COLS = ["Note - ID", "Note - Content", "Note - Person ID", "Note - Deal ID", "Note - Add time", "Note - User"]
HS_DEAL_COLS = [
    "Record ID",
    "Deal Name",
    "Amount",
    "Deal Stage",
    "Pipeline",
    "Close Date",
    "Create Date",
    "Last Modified Date",
    "Deal owner",
    "Associated Contact IDs",
]
HS_NOTE_COLS = ["Record ID", "Note Body", "Activity Date", "Associated Contact IDs", "Associated Deal IDs"]
TS_COLS = ["Show", "Scan date", "Name", "Company", "Title", "Email", "Phone", "Notes", "Follow up?"]


class Exporter:
    def __init__(self, g: Generator, rows: list[Row]):
        self.g, self.rng, self.rows = g, g.rng, rows
        self.fixed: dict[str, list[str]] = {}

    def hs_fixed(self, r: Row) -> list[str]:
        """Country label, lifecycle stage and owner: drawn once per record, so a later export repeats them."""
        if r.source_id not in self.fixed:
            rng = self.rng
            self.fixed[r.source_id] = [
                rng.choice(COUNTRY_NAMES[str(r.values["country"])]),
                rng.choices([x for x, _ in LIFECYCLE], [w for _, w in LIFECYCLE])[0],
                rng.choice(N.OWNERS_HS) if rng.random() < 0.6 else "",
            ]
        return self.fixed[r.source_id]

    def hs_contact(self, r: Row) -> list[object]:
        v = r.values
        country, lc, owner = self.hs_fixed(r)
        return [
            r.source_id,
            v["first"],
            v["last"],
            v["email"],
            v["work"],
            v["mobile"],
            v["company"],
            v["title"],
            v["city"],
            v["region"],
            country,
            lc,
            owner,
            ts(r.created),
            ts(r.modified),
        ]

    def pd_person(self, r: Row) -> list[object]:
        v, rng = r.values, self.rng
        first, last = str(v["first"]), str(v["last"])
        if rng.random() < 0.015:
            first, last = last, first
            r.tags.append("swapped")
        email = str(v["email"])
        work, other = (email, "") if rng.random() < 0.9 else ("", email)
        return [
            r.source_id,
            f"{first} {last}".strip(),
            first,
            last,
            v["company"],
            work,
            other,
            v["work"],
            v["mobile"],
            rng.choice(N.OWNERS_PD),
            rng.choices(["Customer", "Hot lead", "Warm lead", "Cold lead", ""], [5, 1, 2, 2, 3])[0],
            ts(r.created, True),
            ts(r.modified, True),
        ]

    def ts_row(self, r: Row) -> list[object]:
        v, rng = r.values, self.rng
        first, last = str(v["first"]).strip(), str(v["last"])
        x = rng.random()
        if x < 0.3:
            name = f"{last}, {first}"
        elif x < 0.35:
            name = f"{last} {first}"
            r.tags.append("swapped")
        else:
            name = f"{first} {last}"
        phone: object = v["mobile"]
        if isinstance(phone, str) and phone.startswith("+1"):
            y = rng.random()
            if y < 0.45:
                phone = int(phone[2:])
            elif y < 0.47:
                phone = f"{int(phone[2:]) / 1e9:.5f}E+09".replace("0E+09", "E+09")
                r.tags.append("excel_scientific")
            else:
                phone = fmt_phone(rng, phone)
        elif isinstance(phone, str):
            phone = fmt_phone(rng, phone)
        email = v["email"] or rng.choice(["", "", "N/A", "none"])
        scan: object = r.created
        if rng.random() < 0.15:
            scan = f"{r.created.month}/{r.created.day}/{r.created.year % 100}"
        note = rng.choice(
            [
                "",
                "",
                "",
                "wants samples",
                "call after the show",
                "existing customer?",
                "price list",
                f"interested in {rng.choice(N.PRODUCTS)}",
                "booth visit, card on file",
            ]
        )
        return [v.get("show"), scan, name, v["company"], v["title"], email, phone, note, rng.choice(["Y", "N", ""])]


def write_xlsx(path: Path, rows: list[list[object]]) -> None:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "All shows"
    ws.append(["Larkspur Supply: trade show leads, 2024-2026 (shared drive copy, please don't sort)"])
    ws.append([])
    ws.append(TS_COLS)
    for r in rows:
        ws.append(r)
    for row in ws.iter_rows(min_row=4, min_col=2, max_col=2):
        for c in row:
            if isinstance(c.value, dt.datetime):
                c.number_format = "m/d/yyyy h:mm"
    lists = wb.create_sheet("Lists")
    for name, _ in N.SHOWS:
        lists.append([name])
    fixed = dt.datetime(2026, 11, 30, 17, 0)
    wb.properties.created = fixed
    wb.properties.modified = fixed
    wb.properties.creator = "Larkspur trade show team"
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def generate(out: Path, seed: int = SEED) -> dict[str, int]:
    g = Generator(seed)
    rng = g.rng
    g.make_companies(2800)
    g.make_people()
    rows = g.build_rows()
    # Leads imported in 2022 from a purchased list: a name and a company, nothing to reach them by.
    for r in rng.sample([r for r in rows if r.source == "hubspot"], 36):
        r.values["email"], r.values["work"], r.values["mobile"] = "", None, None
        r.tags.append("no_contact_details")
    rows += g.internal_rows()
    g.assign_ids(rows)
    ex = Exporter(g, rows)
    by_src: dict[str, list[Row]] = defaultdict(list)
    for r in sorted(rows, key=lambda r: (r.created, r.source)):
        by_src[r.source].append(r)
    hs = sorted(by_src["hubspot"], key=lambda r: int(r.source_id))
    pd = sorted(by_src["pipedrive"], key=lambda r: int(r.source_id))
    tsr = by_src["tradeshow"]

    write_csv(out / "hubspot" / "contacts.csv", HS_CONTACT_COLS, [ex.hs_contact(r) for r in hs], bom=True)
    write_csv(out / "pipedrive" / "persons.csv", PD_PERSON_COLS, [ex.pd_person(r) for r in pd])

    ts_out = [ex.ts_row(r) for r in tsr]
    # Six rows pasted twice when two sheets were combined.
    for i in rng.sample(range(len(ts_out)), 6):
        ts_out.append(list(ts_out[i]))
        tsr.append(
            Row("tradeshow", "", tsr[i].person, tsr[i].values, tsr[i].created, tsr[i].modified, ["pasted_twice"])
        )
    order = sorted(range(len(ts_out)), key=lambda i: (str(ts_out[i][0]), str(ts_out[i][2])))
    ts_out = [ts_out[i] for i in order]
    tsr = [tsr[i] for i in order]
    write_xlsx(out / "tradeshow" / "leads.xlsx", ts_out)

    # ---- deals
    pd_deals: list[list[object]] = []
    deal_id = 1
    first_pd: dict[str, Row] = {}
    for r in pd:
        if r.person and r.person.id not in first_pd:
            first_pd[r.person.id] = r
    deal_rows_meta: list[str] = []
    for r in pd:
        if r.person is None or rng.random() > 0.6:
            continue
        for _ in range(1 + int(rng.expovariate(1.6))):
            created = r.created + dt.timedelta(days=rng.randint(0, 400))
            if created >= EXPORT_DAY1 - dt.timedelta(days=2):
                continue
            status = rng.choices(["open", "won", "lost"], [40, 36, 24])[0]
            co = r.person.company
            cur = {"US": "USD", "CA": "CAD", "GB": "GBP"}[co.country]
            stage = rng.choice(PD_STAGES)
            pipeline = "Wholesale"
            if status == "open" and created.year == 2022 and len([m for m in deal_rows_meta if m == "old"]) < 12:
                stage, pipeline = "Demo booked (old)", "Old pipeline"
                deal_rows_meta.append("old")
            updated = min(created + dt.timedelta(days=rng.randint(1, 200)), EXPORT_DAY1 - dt.timedelta(hours=5))
            pd_deals.append(
                [
                    deal_id,
                    g.deal_title(str(r.values["company"])),
                    g.deal_value(),
                    cur,
                    pipeline,
                    stage,
                    status,
                    r.source_id,
                    r.values["company"],
                    rng.choice(N.OWNERS_PD),
                    ts(created, True),
                    ts(updated, True),
                    money_close(created, rng).isoformat(),
                    ts(updated, True) if status == "won" else "",
                    rng.choice(LOST_REASONS) if status == "lost" else "",
                ]
            )
            deal_id += rng.choice([1, 1, 1, 2])
    pd_ids = {r.source_id for r in pd}
    max_pid = max(int(i) for i in pd_ids)
    # Nine deals whose person was deleted from Pipedrive after the deal was made.
    for k, i in enumerate(rng.sample(range(len(pd_deals)), 9)):
        pd_deals[i][7] = str(max_pid + 40 + k * 7)
    pd_deals.sort(key=lambda d: int(str(d[0])))
    write_csv(out / "pipedrive" / "deals.csv", PD_DEAL_COLS, pd_deals)

    hs_deals: list[list[object]] = []
    hid = 30_000_101
    hs_people = [r for r in hs if r.person is not None]
    for r in hs_people:
        if rng.random() > 0.07:
            continue
        created = r.created + dt.timedelta(days=rng.randint(0, 300))
        if created >= EXPORT_DAY1 - dt.timedelta(days=2):
            continue
        stage = rng.choices(HS_STAGES, [8, 8, 6, 5, 5, 40, 28])[0]
        assoc = [r.source_id]
        colleagues = [
            q for q in hs_people if q.person and r.person and q.person.company is r.person.company and q is not r
        ]
        if colleagues and rng.random() < 0.15:
            assoc.append(rng.choice(colleagues).source_id)
        amount = "" if rng.random() < 0.03 else g.deal_value()
        hs_deals.append(
            [
                hid,
                g.deal_title(str(r.values["company"])),
                amount,
                stage,
                "Sales Pipeline",
                money_close(created, rng).isoformat(),
                ts(created),
                ts(min(created + dt.timedelta(days=30), EXPORT_DAY1 - dt.timedelta(hours=4))),
                rng.choice(N.OWNERS_HS[:6]),
                ";".join(assoc),
            ]
        )
        hid += rng.choice([1, 2, 5])
    write_csv(out / "hubspot" / "deals.csv", HS_DEAL_COLS, hs_deals, bom=True)

    # ---- notes
    pd_notes: list[list[object]] = []
    nid = 1
    deals_by_person: dict[str, list[list[object]]] = defaultdict(list)
    for d in pd_deals:
        deals_by_person[str(d[7])].append(d)
    for r in pd:
        if r.person is None:
            continue
        for _ in range(int(rng.expovariate(0.6))):
            added = min(r.created + dt.timedelta(days=rng.randint(0, 600)), EXPORT_DAY1 - dt.timedelta(hours=6))
            deal = (
                rng.choice(deals_by_person[r.source_id])[0]
                if deals_by_person[r.source_id] and rng.random() < 0.4
                else ""
            )
            pd_notes.append([nid, g.note_text(True), r.source_id, deal, ts(added, True), rng.choice(N.OWNERS_PD)])
            nid += 1
    for i in rng.sample(range(len(pd_notes)), 16):
        pd_notes[i][2], pd_notes[i][3] = str(max_pid + 300 + i % 50), ""
    write_csv(out / "pipedrive" / "notes.csv", PD_NOTE_COLS, pd_notes)

    hs_notes: list[list[object]] = []
    hn = 70_000_001
    hs_deal_by_contact = {str(d[9]).split(";")[0]: d[0] for d in hs_deals}
    for r in hs_people:
        if rng.random() > 0.13:
            continue
        added = min(r.created + dt.timedelta(days=rng.randint(0, 500)), EXPORT_DAY1 - dt.timedelta(hours=6))
        hs_notes.append(
            [hn, g.note_text(rng.random() < 0.3), ts(added), r.source_id, hs_deal_by_contact.get(r.source_id, "")]
        )
        hn += rng.choice([1, 3, 4])
    write_csv(out / "hubspot" / "notes.csv", HS_NOTE_COLS, hs_notes, bom=True)

    # ---- day 2: what changed in the next three days
    day2_contacts = day2(g, ex, hs, pd, out)
    day2_deals(g, pd_deals, out)

    # ---- truth
    truth = []
    for r in hs + pd:
        truth.append([r.source, r.source_id, r.person.id if r.person else "internal", ";".join(sorted(set(r.tags)))])
    for i, r in enumerate(tsr):
        truth.append(
            ["tradeshow", f"row {i + 4}", r.person.id if r.person else "internal", ";".join(sorted(set(r.tags)))]
        )
    for r in day2_contacts:
        truth.append(
            ["hubspot", r.source_id, r.person.id if r.person else "internal", ";".join(sorted(set(r.tags + ["day2"])))]
        )
    write_csv(out / "truth.csv", ["source", "source_id", "person_id", "planted"], truth)

    counts = {
        "hubspot contacts": len(hs),
        "pipedrive persons": len(pd),
        "trade-show rows": len(tsr),
        "people": len({r.person.id for r in rows if r.person}),
        "companies": len(g.companies),
        "pipedrive deals": len(pd_deals),
        "hubspot deals": len(hs_deals),
        "pipedrive notes": len(pd_notes),
        "hubspot notes": len(hs_notes),
        "day-2 hubspot contacts": len(day2_contacts),
    }
    write_planted(out, rows + day2_contacts, tsr, counts, seed)
    return counts


def day2(g: Generator, ex: Exporter, hs: list[Row], pd: list[Row], out: Path) -> list[Row]:
    """HubSpot's contacts export three days later, filtered to records modified since the first export."""
    rng = g.rng
    out_rows: list[Row] = []
    t0 = EXPORT_DAY1 + dt.timedelta(hours=4)
    # 1. Existing contacts that changed: a new title, a phone added, a lifecycle stage moved on.
    changed = rng.sample([r for r in hs if r.person is not None and r.values["email"]], 70)
    for r in changed:
        r2 = Row(
            "hubspot",
            r.source_id,
            r.person,
            dict(r.values),
            r.created,
            g.when(t0, EXPORT_DAY2 - dt.timedelta(hours=2)),
            ["updated"],
        )
        what = rng.choice(["title", "phone", "lifecycle", "company"])
        if what == "phone" and r.person and r.person.mobile and not r.values["mobile"]:
            r2.values["mobile"] = fmt_phone(rng, r.person.mobile)  # a mobile number added
        elif what == "lifecycle":
            fixed = ex.hs_fixed(r)
            stages = [x for x, _ in LIFECYCLE]
            fixed[1] = stages[min(stages.index(fixed[1]) + 1, stages.index("Customer"))]  # moved along the funnel
        elif what == "company" and r.person and r.values["company"] != r.person.company.legal:
            r2.values["company"] = r.person.company.legal  # the company's legal name typed in
        else:
            titles = ["Purchasing Manager", "Director of Operations", "General Manager", "Owner"]
            r2.values["title"] = rng.choice([t for t in titles if t != r.values["title"]])  # a new title
        out_rows.append(r2)
    # 2. New sign-ups: some brand new, some already known to sales in Pipedrive.
    new_people = []
    for _ in range(30):
        co = rng.choice(g.companies)
        first, last = g.pick_name()
        p = Person(
            id=f"P{len(g.people) + 1:05d}",
            first=first,
            last=last,
            company=co,
            title=rng.choice(["Office Manager", "Owner", "Buyer"]),
            email=g.work_email(co, first, last, g.taken)
            if not co.uses_free_mail
            else g.free_email(first, last, g.taken),
            mobile=g.phones.new(co.country, co.area),
            created=g.when(t0, EXPORT_DAY2 - dt.timedelta(hours=3)),
        )
        g.people.append(p)
        new_people.append(p)
    known = rng.sample([r.person for r in pd if r.person is not None and not any(q.person is r.person for q in hs)], 10)
    nid = g.next_id["hubspot"]
    for p in new_people + known:
        created = g.when(t0, EXPORT_DAY2 - dt.timedelta(hours=3))
        r = g.rows_for(p, "hubspot", older=False, heavy=False, created=created)
        r.modified = created + dt.timedelta(minutes=rng.randint(0, 50))
        r.source_id = str(nid)
        nid += rng.choice([1, 1, 2])
        if p in known:
            r.tags.append("known_to_sales")
        out_rows.append(r)
        # A form webhook that fired twice: same submission, two HubSpot records a few seconds apart.
        if p in new_people[:3]:
            twin = Row(
                "hubspot",
                str(nid),
                p,
                dict(r.values),
                r.created + dt.timedelta(seconds=4),
                r.modified + dt.timedelta(seconds=4),
                r.tags + ["webhook_retry"],
            )
            nid += 1
            out_rows.append(twin)
    write_csv(
        out / "day2" / "hubspot" / "contacts.csv",
        HS_CONTACT_COLS,
        [ex.hs_contact(r) for r in sorted(out_rows, key=lambda r: int(r.source_id))],
        bom=True,
    )
    return [r for r in out_rows if "updated" not in r.tags]


def day2_deals(g: Generator, pd_deals: list[list[object]], out: Path) -> None:
    rng = g.rng
    t0 = EXPORT_DAY1 + dt.timedelta(hours=4)
    rows = []
    for d in rng.sample([d for d in pd_deals if d[6] == "open" and d[5] in PD_STAGES], 30):
        d2 = list(d)
        upd = g.when(t0, EXPORT_DAY2 - dt.timedelta(hours=2))
        r = rng.random()
        if r < 0.5:
            d2[6], d2[13] = "won", ts(upd, True)
        elif r < 0.7:
            d2[6], d2[14] = "lost", rng.choice(LOST_REASONS[:4])
        else:
            d2[5] = PD_STAGES[min(PD_STAGES.index(str(d2[5])) + 1, len(PD_STAGES) - 1)]
            d2[2] = g.deal_value()
        d2[11] = ts(upd, True)
        rows.append(d2)
    write_csv(out / "day2" / "pipedrive" / "deals.csv", PD_DEAL_COLS, sorted(rows, key=lambda d: int(str(d[0]))))


def write_planted(out: Path, rows: list[Row], tsr: list[Row], counts: dict[str, int], seed: int) -> None:
    tags = Counter(t for r in rows + tsr for t in set(r.tags))
    lines = [
        "# What's in the sample data",
        "",
        "Generated by `carryover sample` (src/carryover/sample/generate.py, seed "
        f"{seed}). Don't edit by hand: a test regenerates it and compares.",
        "",
        "| | Count |",
        "|---|---:|",
    ]
    lines += [f"| {k} | {v:,} |" for k, v in counts.items()]
    lines += [
        "",
        "Differences planted between rows of the same person (a row can carry several):",
        "",
        "| Planted | Rows |",
        "|---|---:|",
    ]
    lines += [f"| `{k}` | {v:,} |" for k, v in sorted(tags.items(), key=lambda kv: -kv[1])]
    (out / "PLANTED.md").write_text("\n".join(lines) + "\n")


if __name__ == "__main__":  # pragma: no cover
    import sys

    print(generate(Path(sys.argv[1] if len(sys.argv) > 1 else "data/sample")))
