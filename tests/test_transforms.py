from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from carryover.transforms import REGISTRY, Ctx, Invalid, split_name


def t(name: str, v: object, arg: object = None, **values: object) -> object:
    return REGISTRY[name](v, arg, Ctx(values=dict(values), maps={"stages": {"Lead In": "New"}}))


@pytest.mark.parametrize(
    ("raw", "out"),
    [
        (" Jane.Doe@Example.COM ", "jane.doe@example.com"),
        ("mailto:sam@shop.co", "sam@shop.co"),
        ("pat@gmial.com", "pat@gmail.com"),  # a known free-mail typo
        ("pat@gmial.co.uk", "pat@gmial.co.uk"),  # anything else is left as typed
        ("ops+webinar@harbor.net", "ops+webinar@harbor.net"),  # plus tags stay in the stored address
        ("N/A", None),
        ("none", None),
        ("", None),
    ],
)
def test_email(raw: str, out: str | None) -> None:
    assert t("email", raw) == out


def test_email_rejects_what_is_not_an_address() -> None:
    with pytest.raises(Invalid, match="not an email address"):
        t("email", "call the front desk")


@pytest.mark.parametrize(
    ("raw", "arg", "out"),
    [
        ("(303) 555-0123", None, "+13035550123"),
        ("303.555.0123 x45", None, "+13035550123;ext=45"),
        (3035550123, None, "+13035550123"),  # a spreadsheet cell holding a number
        (3035550123.0, None, "+13035550123"),
        ("020 7946 0123", {"default": "US", "fallback": ["GB"]}, "+442079460123"),
        ("020 7946 0123", {"default": "US", "fallback": "GB"}, "+442079460123"),  # one region, not a list
        ("+44 (0)20 7946 0123", None, "+442079460123"),
    ],
)
def test_phone(raw: object, arg: object, out: str) -> None:
    assert t("phone", raw, arg) == out


def test_phone_reads_the_rows_country() -> None:
    assert t("phone", "020 7946 0123", {"region_from": "country"}, country="GB") == "+442079460123"


def test_phone_refuses_spreadsheet_scientific_notation() -> None:
    with pytest.raises(Invalid, match="scientific notation"):
        t("phone", "3.03555E+09")


def test_dates_and_money() -> None:
    assert t("datetime", "2026-03-09 15:10") == dt.datetime(2026, 3, 9, 15, 10)
    assert t("datetime", "3/9/26") == dt.datetime(2026, 3, 9)
    assert t("date", "2026-03-09") == dt.date(2026, 3, 9)
    assert t("money", "$12,400.5") == Decimal("12400.50")
    with pytest.raises(Invalid):
        t("money", "about 5k")
    with pytest.raises(Invalid):
        t("datetime", "next Tuesday")


@pytest.mark.parametrize(
    ("raw", "arg", "out"),
    [
        ("7100", None, "7100.00"),
        ("USD 2,490.00", None, "2490.00"),
        ("1 234.56", None, "1234.56"),
        ("-1,234.00", None, "-1234.00"),
        ("1234.5000", None, "1234.50"),
        (2490, None, "2490.00"),  # a spreadsheet cell
        (1349.9999999999998, None, "1350.00"),  # a formula's float noise
        ("1.234,56", {"decimal": ","}, "1234.56"),
        ("12.400,00 €", {"decimal": ","}, "12400.00"),
        ("12,5", {"decimal": ","}, "12.50"),
    ],
)
def test_money_reads_separators(raw: object, arg: object, out: str) -> None:
    assert t("money", raw, arg) == Decimal(out)


@pytest.mark.parametrize(
    "raw", ["1.234,56", "12.400,00 €", "12,5", "1 234,56", "1,23,456", "12.400", "2.500 €", "EUR 1.500", "12.345"]
)
def test_money_never_guesses_a_separator(raw: str) -> None:
    # Read loosely these would be 1.23, 12.40, 125, 123456, 123456, 12.40, 2.50, 1.50 and 12.35: wrong totals that
    # still tie out. Three digits after the point could be a thousands group, so those are refused too.
    with pytest.raises(Invalid):
        t("money", raw)


def test_money_with_a_decimal_comma_refuses_a_thousands_lookalike() -> None:
    with pytest.raises(Invalid, match="could be a decimal or thousands"):
        t("money", "12,400", {"decimal": ","})


def test_names_and_text() -> None:
    assert t("fix_encoding", "JosÃ©") == "José"
    assert t("fix_encoding", "lã³pez") == "lópez"  # garbled, then lowercased
    assert t("fix_encoding", "São Paulo") == "São Paulo"  # real accents are left alone
    assert t("name_case", "MCDONALD") == "McDonald"
    assert t("name_case", "o'brien-smith") == "O'Brien-Smith"
    assert t("name_case", "DeShawn") == "DeShawn"  # mixed case was typed on purpose
    assert t("html_text", "<p>Wants case pricing &amp; samples.</p><div>Call Thu<br></div>") == (
        "Wants case pricing & samples.\nCall Thu"
    )
    assert t("country", "United States") == "US"
    assert t("map", "lead in", "stages") == "New"
    with pytest.raises(Invalid, match="no entry in maps.stages"):
        t("map", "Demo booked (old)", "stages")


def test_split_name() -> None:
    assert split_name("Garcia, Maria") == ("Maria", "Garcia")
    assert split_name("Mary Ann Lee") == ("Mary Ann", "Lee")
    assert split_name("Cher") == ("Cher", None)
