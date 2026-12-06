"""mapping.yml: where each source's files are, how its columns map onto the target, and the rules for matching and
survivorship. Loaded into pydantic models so a typo fails at load time with the path to the bad key."""

from __future__ import annotations

import difflib
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from carryover.schema import ENTITIES, FIELDS, INPUT_ONLY, LINKS, Entity


class ConfigError(Exception):
    """A problem in mapping.yml or decisions.yml, phrased for the person editing it."""


def suggest(word: str, options: list[str] | tuple[str, ...]) -> str:
    w = word.lower().strip()
    close = [o for o in options if o.lower().strip() == w]
    close = close or difflib.get_close_matches(word, list(options), n=1, cutoff=0.6)
    close = close or [o for o in options if len(o) >= 3 and (w.startswith(o.lower()) or o.lower().startswith(w))]
    return f" Did you mean '{close[0]}'?" if close else ""


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


TransformSpec = str | dict[str, Any]


class FieldSpec(Strict):
    """One target field: a source column (`from`) or a constant (`const`), then transforms in order."""

    # A column, or a list of columns where the first non-empty one wins ("Email - Work", then "Email - Other").
    from_: str | list[str] | None = Field(default=None, alias="from")
    const: str | None = None
    transforms: list[TransformSpec] = Field(default_factory=lambda: list[TransformSpec](["trim"]))

    @property
    def columns(self) -> list[str]:
        return [] if self.from_ is None else [self.from_] if isinstance(self.from_, str) else list(self.from_)

    @model_validator(mode="after")
    def one_source(self) -> FieldSpec:
        if (self.from_ is None) == (self.const is None):
            raise ValueError("give exactly one of 'from' (a column) or 'const' (a fixed value)")
        return self


class LinkSpec(Strict):
    """A column holding the source ids this row points at (a deal's person, a note's deal)."""

    from_: str = Field(alias="from")
    split: str | None = None  # HubSpot exports several associated ids in one cell, separated by ';'


class EntitySpec(Strict):
    file: str
    sheet: str | None = None  # spreadsheets only
    header_row: int = 1  # spreadsheets only: the row the column names are on (1-based)
    id: str  # the column with the source's own id, or "row" to use the spreadsheet row number
    updated: str | None = None  # the target field that says when the row last changed (watermark, survivorship)
    fields: dict[str, FieldSpec]
    links: dict[str, LinkSpec] = Field(default_factory=dict)

    @field_validator("fields", mode="before")
    @classmethod
    def shorthand(cls, v: Any) -> Any:
        # `title: Job Title` is short for `title: {from: Job Title}`.
        if isinstance(v, dict):
            return {k: ({"from": s} if isinstance(s, str) else s) for k, s in v.items()}
        return v


class SourceSpec(Strict):
    contacts: EntitySpec | None = None
    deals: EntitySpec | None = None
    notes: EntitySpec | None = None

    def entities(self) -> list[tuple[Entity, EntitySpec]]:
        return [(e, s) for e in ENTITIES if (s := getattr(self, e)) is not None]


class ExcludeRule(Strict):
    """Rows that must not move (staff, test records). They become rejects with this reason."""

    entity: Entity = "contacts"
    field: str
    domain: str | None = None  # match the email's domain
    equals: str | None = None
    reason: str


Rule = Literal["newest", "oldest", "priority"]


class Furthest(Strict):
    """The value furthest along an ordered list, such as a lifecycle stage, which only ever moves forward."""

    furthest: list[str]


class Survivorship(Strict):
    source_priority: list[str]
    default: Rule = "newest"
    fields: dict[str, Rule | Furthest] = Field(default_factory=dict)


class Points(Strict):
    """The points a pair of contacts earns for each kind of evidence. See match/score.py."""

    email: float = 6
    shared_mailbox: float = 1
    phone: float = 4
    shared_line: float = 1
    name: float = 4
    name_close: float = 2
    name_conflict: float = -4
    surname_differs: float = -2
    company: float = 3
    company_close: float = 1


class Matching(Strict):
    merge_at: float = 7
    review_at: float = 5
    points: Points = Field(default_factory=Points)
    # A phone number seen with this many different names is a switchboard, not a person.
    shared_line_names: int = 3
    # Candidate blocks bigger than this are skipped and counted in the report (a key shared by that many records
    # identifies a company or a placeholder, not a person).
    max_block: int = 60

    @model_validator(mode="after")
    def ordered(self) -> Matching:
        if self.review_at > self.merge_at:
            raise ValueError(f"review_at ({self.review_at}) must not be above merge_at ({self.merge_at})")
        return self


class Mapping(Strict):
    version: Literal[1]
    data: str = "."  # folder the source files are in, relative to mapping.yml
    target: str = "duckdb:///.carryover/target.duckdb"
    sources: dict[str, SourceSpec]
    maps: dict[str, dict[str, str]] = Field(default_factory=dict)
    exclude: list[ExcludeRule] = Field(default_factory=list)
    # Per entity, groups of fields; a row needs at least one value from every group.
    required: dict[Entity, list[list[str]]] = Field(default_factory=dict)
    survivorship: Survivorship
    matching: Matching = Field(default_factory=Matching)

    # Set by load(); not part of the file.
    root: Path = Field(default=Path("."), exclude=True)

    @property
    def data_dir(self) -> Path:
        return (self.root / self.data).resolve()

    def entity_specs(self, entity: Entity) -> list[tuple[str, EntitySpec]]:
        return [(name, s) for name, src in self.sources.items() if (s := getattr(src, entity)) is not None]

    def check(self) -> None:
        """Cross-field checks pydantic can't express: target field names, transforms and their options, maps and links
        that exist."""
        from carryover.transforms import problems as transform_problems  # transforms imports this module

        problems: list[str] = []
        for name, src in self.sources.items():
            for entity, spec in src.entities():
                where = f"sources.{name}.{entity}"
                allowed = FIELDS[entity] + INPUT_ONLY[entity]
                for f, fs in spec.fields.items():
                    if f not in allowed:
                        problems.append(
                            f"{where}.fields.{f}: '{f}' is not a {entity} field.{suggest(f, allowed)}"
                            f" Fields: {', '.join(allowed)}."
                        )
                    for t in fs.transforms:
                        problems += [
                            f"{where}.fields.{f}.transforms: {p}" for p in transform_problems(t, list(spec.fields))
                        ]
                        if isinstance(t, dict) and "map" in t and t["map"] not in self.maps:
                            problems.append(
                                f"{where}.fields.{f}: map '{t['map']}' is not defined under maps."
                                f"{suggest(str(t['map']), list(self.maps))}"
                            )
                if spec.updated and spec.updated not in spec.fields:
                    problems.append(f"{where}.updated: '{spec.updated}' is not one of this entity's fields.")
                for link in spec.links:
                    if link not in LINKS[entity]:
                        problems.append(
                            f"{where}.links.{link}: {entity} can link to {', '.join(LINKS[entity]) or 'nothing'}."
                        )
        for p in self.survivorship.source_priority:
            if p not in self.sources:
                problems.append(f"survivorship.source_priority: '{p}' is not a source.{suggest(p, list(self.sources))}")
        missing = [s for s in self.sources if s not in self.survivorship.source_priority]
        if missing:
            problems.append(f"survivorship.source_priority: add {', '.join(missing)} so every source has a rank.")
        for f in self.survivorship.fields:
            if f not in FIELDS["contacts"]:
                problems.append(f"survivorship.fields.{f}: not a contact field.{suggest(f, FIELDS['contacts'])}")
        for entity, groups in self.required.items():
            for g in groups:
                for f in g:
                    if f not in FIELDS[entity]:
                        problems.append(
                            f"required.{entity}: '{f}' is not a {entity} field.{suggest(f, FIELDS[entity])}"
                        )
        if problems:
            raise ConfigError("mapping.yml has problems:\n  - " + "\n  - ".join(problems))


def load(path: Path) -> Mapping:
    try:
        raw = yaml.safe_load(path.read_text())
    except FileNotFoundError:
        raise ConfigError(f"{path} not found. Run from the folder with mapping.yml, or pass --mapping.") from None
    except yaml.YAMLError as e:
        raise ConfigError(f"{path} is not valid YAML: {e}") from None
    try:
        m = Mapping.model_validate(raw)
    except ValidationError as e:
        lines = []
        for err in e.errors():
            loc = ".".join(str(x) for x in err["loc"] if not str(x).startswith("function-"))
            lines.append(f"{loc}: {err['msg']}")
        raise ConfigError(f"{path.name} has problems:\n  - " + "\n  - ".join(lines)) from None
    m.root = path.parent.resolve()
    m.check()
    return m
