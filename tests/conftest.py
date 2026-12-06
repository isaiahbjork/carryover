"""A small, hand-written migration for the plan/apply tests: two CRMs, five people, one deal each way."""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from carryover.pipeline import Workspace

MAPPING = """
version: 1
data: data
target: duckdb:///.carryover/target.duckdb
sources:
  crm_a:
    contacts:
      file: a_contacts.csv
      id: id
      updated: updated_at
      fields:
        first_name: {from: first, transforms: [trim, name_case]}
        last_name:  {from: last, transforms: [trim, name_case]}
        email:      {from: email, transforms: [email]}
        mobile:     {from: phone, transforms: [{phone: {default: US}}]}
        company:    company
        updated_at: {from: updated, transforms: [datetime]}
    deals:
      file: a_deals.csv
      id: id
      links:
        contact: {from: person}
      fields:
        title:    title
        amount:   {from: amount, transforms: [money]}
        currency: {const: USD}
        stage:    {from: stage, transforms: [{map: stages}]}
  crm_b:
    contacts:
      file: b_contacts.csv
      id: id
      updated: updated_at
      fields:
        name:       {from: name, transforms: [trim, name_case]}
        email:      {from: email, transforms: [email]}
        mobile:     {from: mobile, transforms: [{phone: {default: US}}]}
        company:    org
        updated_at: {from: modified, transforms: [datetime]}
maps:
  stages: {Open: Qualified, Won: Closed}
required:
  contacts:
    - [first_name, last_name, email]
    - [email, mobile, company]
  deals:
    - [stage]
survivorship:
  source_priority: [crm_a, crm_b]
  default: newest
  fields:
    first_name: priority
    last_name: priority
    email: priority
"""

A_CONTACTS = """
id,first,last,email,phone,company,updated
1,Robert,Fisher,bob.fisher@harborfoods.com,(303) 555-0101,Harbor Foods,2026-01-05 10:00
2,Maria,González,maria@quarrybakery.com,,Quarry Bakery,2026-02-01 09:00
3,ANNE,PARK,anne.park@gmail.com,303.555.0144,Park Dental,2026-03-01 12:00
4,Jose,Ruiz,,,,2026-03-02 12:00
"""

B_CONTACTS = """
id,name,email,mobile,org,modified
b1,Bob Fisher,Bob.Fisher+promo@HarborFoods.com,,Harbor Foods LLC,2026-04-01 08:00
b2,"Gonzalez, Maria",maria@quarrybakery.com,+1 720 555 0188,Quarry Bakery Inc.,2026-01-15 08:00
b3,Mark Park,anne.park@gmail.com,,Park Dental,2026-02-10 08:00
b4,Theo Lindqvist,theo@lindqvist.studio,,Lindqvist Studio,2026-02-11 08:00
"""

A_DEALS = """
id,title,amount,stage,person
10,Harbor Foods - annual supply,"$12,400.00",Won,1
11,Quarry Bakery - boxes,850,Open,2
12,Old lead,100,Demo,3
13,Orphaned deal,500,Open,99
"""


def write(folder: Path, name: str, text: str) -> None:
    (folder / name).write_text(textwrap.dedent(text).lstrip())


@pytest.fixture
def small(tmp_path: Path) -> Workspace:
    data = tmp_path / "data"
    data.mkdir()
    write(tmp_path, "mapping.yml", MAPPING)
    write(data, "a_contacts.csv", A_CONTACTS)
    write(data, "b_contacts.csv", B_CONTACTS)
    write(data, "a_deals.csv", A_DEALS)
    return Workspace.open(tmp_path / "mapping.yml")
