"""Devise imposée par la région : un client hors d'Afrique paie toujours les prix Europe."""

from pathlib import Path

import pytest
from starlette.requests import Request

from digital360.modules.catalog.api.routes import visitor_country
from digital360.modules.catalog.domain.models import (
    AFRICAN_COUNTRIES,
    Catalog,
    Currency,
    is_african_number,
)
from digital360.modules.diagnostics.domain.seeds import load_catalog, load_questionnaire


@pytest.fixture(scope="module")
def catalog() -> Catalog:
    return load_catalog(Path("config/seeds/catalog.v7.yaml"))


@pytest.mark.parametrize(
    "number",
    [
        "+2290190493132",  # Bénin
        "+2250700000000",  # Côte d'Ivoire
        "+241062758438",  # Gabon
        "+212600000000",  # Maroc
        "+201000000000",  # Égypte
        "+27820000000",  # Afrique du Sud
        "+2348000000000",  # Nigeria
    ],
)
def test_should_recognize_african_numbers(number: str) -> None:
    assert is_african_number(number)


@pytest.mark.parametrize(
    "number",
    [
        "+33612345678",  # France
        "+32470000000",  # Belgique
        "+41790000000",  # Suisse
        "+15145550000",  # Canada
        "+262692000000",  # La Réunion : département français, prix Europe
        "+2975600000",  # Aruba : indicatif en +2 mais hors d'Afrique
        "+299320000",  # Groenland
    ],
)
def test_should_not_count_other_numbers_as_african(number: str) -> None:
    assert not is_african_number(number)


def test_should_impose_europe_prices_when_a_number_is_outside_africa(catalog: Catalog) -> None:
    # Pays déclaré africain, mais WhatsApp français : prix Europe, sans échappatoire
    assert catalog.currency_for("CI", ("+2250700000000", "+33612345678")) is Currency.EUR


def test_should_keep_country_currency_for_african_numbers(catalog: Catalog) -> None:
    assert catalog.currency_for("CI", ("+2250700000000", None)) is Currency.XOF
    assert catalog.currency_for("GA", ("+241062758438",)) is Currency.XAF


def test_should_fall_back_to_country_without_number(catalog: Catalog) -> None:
    assert catalog.currency_for("FR", (None, None)) is Currency.EUR
    assert catalog.currency_for("BJ", ()) is Currency.XOF


def test_should_price_europe_offers_with_market_prices(catalog: Catalog) -> None:
    prices = {
        product.code: (price.amount, price.period)
        for product in catalog.products
        if product.public and (price := catalog.price_for(product, Currency.EUR))
    }

    # Centimes HT, prix fixés d'après l'étude de marché du 2026-10-10
    assert prices == {
        "DIGITAL_START": (69000, "NONE"),
        "DIGITAL_ESSENTIAL": (29000, "MONTH"),
        "DIGITAL_GROWTH": (49000, "MONTH"),
        "DIGITAL_PERFORMANCE": (99000, "MONTH"),
    }


def test_should_keep_african_prices_unchanged(catalog: Catalog) -> None:
    prices = {
        product.code: price.amount
        for product in catalog.products
        if (price := product.price_in(Currency.XOF))
    }

    # v7 : Start passe de 109 900 à 199 900 FCFA HT
    assert prices == {
        "DIGITAL_START": 199900,
        "DIGITAL_ESSENTIAL": 45000,
        "DIGITAL_GROWTH": 75000,
        "DIGITAL_PERFORMANCE": 150000,
    }


def test_should_derive_central_africa_start_price_from_west_africa(catalog: Catalog) -> None:
    start = catalog.product("DIGITAL_START")
    assert start is not None
    price = catalog.price_for(start, Currency.XAF)
    assert price is not None and price.amount == 199900


@pytest.mark.parametrize(
    "country", ["FR", "BE", "CH", "LU", "MC", "DE", "ES", "IT", "PT", "NL", "GB", "CA"]
)
def test_should_bill_every_european_country_of_the_questionnaire_in_euros(
    catalog: Catalog, country: str
) -> None:
    assert catalog.currency_for(country) is Currency.EUR


def test_should_list_european_countries_in_questionnaire() -> None:
    questionnaire = load_questionnaire(Path("config/seeds/questionnaire.v3.yaml"))
    country = questionnaire.question("country")
    assert country is not None

    values = {option.value for option in country.options}

    assert {"BE", "CH", "LU", "MC", "DE", "ES", "IT", "PT", "NL", "GB", "CA"} <= values


# ── Devise affichée à un visiteur anonyme, d'après le pays de son adresse IP ──


@pytest.mark.parametrize(
    ("country", "expected"),
    [
        ("CI", Currency.XOF),  # pays configuré
        ("CM", Currency.XAF),
        ("FR", Currency.EUR),
        ("US", Currency.EUR),  # hors d'Afrique, non configuré : prix Europe
        ("JP", Currency.EUR),
        ("RE", Currency.EUR),  # La Réunion : département français
        ("NG", Currency.XOF),  # Afrique, non configuré : devise par défaut
        ("MA", Currency.XOF),
        (None, Currency.XOF),  # pays inconnu
    ],
)
def test_should_pick_visitor_currency_from_ip_country(
    catalog: Catalog, country: str | None, expected: Currency
) -> None:
    assert catalog.visitor_currency(country) is expected


def test_should_list_every_african_country() -> None:
    assert len(AFRICAN_COUNTRIES) == 55  # 54 États + Sahara occidental
    assert {"CI", "SN", "CM", "ZA", "EG", "MA"} <= AFRICAN_COUNTRIES
    assert not {"FR", "RE", "YT", "US"} & AFRICAN_COUNTRIES


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("FR", "FR"),
        ("ci", "CI"),
        (" US ", "US"),
        ("", None),
        (None, None),
        ("FRA", None),
        ("1A", None),
    ],
)
def test_should_read_visitor_country_from_vercel_header(
    header: str | None, expected: str | None
) -> None:
    headers = [(b"x-vercel-ip-country", header.encode())] if header is not None else []
    request = Request({"type": "http", "headers": headers, "query_string": b""})
    assert visitor_country(request) == expected


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        (b"visitor_country=FR", "FR"),
        (b"currency=EUR&visitor_country=us", "US"),
        (b"visitor_country=XX&visitor_country=BJ", "BJ"),  # la valeur ajoutée par Vercel gagne
        (b"visitor_country=France", None),
    ],
)
def test_should_read_visitor_country_added_by_vercel_relay(query: bytes, expected: str) -> None:
    request = Request({"type": "http", "headers": [], "query_string": query})
    assert visitor_country(request) == expected
