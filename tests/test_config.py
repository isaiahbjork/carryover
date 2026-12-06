from __future__ import annotations

from pathlib import Path

import pytest

from carryover import readers
from carryover.config import ConfigError, load
from carryover.pipeline import Workspace


def broken(small: Workspace, old: str, new: str) -> Path:
    path = small.root / "mapping.yml"
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new))
    return path


def test_unknown_field_names_the_path_and_suggests(small: Workspace) -> None:
    with pytest.raises(
        ConfigError,
        match=r"sources.crm_a.contacts.fields.emial: 'emial' is not a contacts field. Did you mean 'email'\?",
    ):
        load(
            broken(
                small,
                "email:      {from: email, transforms: [email]}\n        mobile",
                "emial:      {from: email}\n        mobile",
            )
        )


@pytest.mark.parametrize(
    ("old", "new", "error"),
    [
        (
            "{phone: {default: US}}]}\n        company",
            "{phone: {defualt: GB}}]}\n        company",
            r"crm_a.contacts.fields.mobile.transforms: phone has no option 'defualt'. Did you mean 'default'\?",
        ),
        (
            "{phone: {default: US}}]}\n        company",
            "{phone: {region_from: countyr}}]}\n        company",
            r"region_from 'countyr' is not a field of this entity",
        ),
        (
            "{phone: {default: US}}]}\n        company",
            "{phone: {default: XX}}]}\n        company",
            r"'XX' is not a region code",
        ),
        (
            "transforms: [email]}\n        mobile:     {from: phone",
            "transforms: [emial]}\n        mobile:     {from: phone",
            r"crm_a.contacts.fields.email.transforms: unknown transform 'emial'. Did you mean 'email'\?",
        ),
        ("transforms: [money]", "transforms: [{money: {decimal: ';'}}]", r"money takes \{decimal"),
    ],
)
def test_transforms_and_their_options_are_checked_at_load(small: Workspace, old: str, new: str, error: str) -> None:
    # Before, these passed `carryover check` and failed (or silently read every number as US) during staging.
    with pytest.raises(ConfigError, match=error):
        load(broken(small, old, new))


def test_undefined_map(small: Workspace) -> None:
    with pytest.raises(ConfigError, match="map 'stage' is not defined under maps. Did you mean 'stages'"):
        load(broken(small, "{map: stages}", "{map: stage}"))


def test_thresholds_in_the_wrong_order(small: Workspace) -> None:
    path = small.root / "mapping.yml"
    path.write_text(path.read_text() + "matching:\n  merge_at: 4\n  review_at: 6\n")
    with pytest.raises(ConfigError, match="review_at"):
        load(path)


def test_missing_column_lists_the_closest(small: Workspace) -> None:
    m = load(broken(small, "company:    org", "company:    organisation"))
    spec = m.sources["crm_b"].contacts
    assert spec is not None
    with pytest.raises(ConfigError, match="has no column 'organisation'. Did you mean 'org'"):
        readers.read(m.data_dir, spec, "sources.crm_b.contacts")


def test_not_yaml(tmp_path: Path) -> None:
    p = tmp_path / "mapping.yml"
    p.write_text("version: 1\nsources: [unclosed\n")
    with pytest.raises(ConfigError, match="not valid YAML"):
        load(p)
