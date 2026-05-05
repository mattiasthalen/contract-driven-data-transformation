from das_cli.bootstrap.naming import snake_case


def test_camel_case() -> None:
    assert snake_case("ProductId") == "product_id"
    assert snake_case("ListPrice") == "list_price"
    assert snake_case("ProductNumber") == "product_number"


def test_acronyms() -> None:
    assert snake_case("URLSlug") == "url_slug"
    assert snake_case("HTTPSConnection") == "https_connection"


def test_already_snake() -> None:
    assert snake_case("already_snake") == "already_snake"


def test_all_lower() -> None:
    assert snake_case("name") == "name"


def test_with_digits() -> None:
    assert snake_case("AddressLine1") == "address_line1"


def test_empty() -> None:
    assert snake_case("") == ""
