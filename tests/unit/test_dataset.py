from das_cli.dlt_glue.dataset import resolve_dataset_name


def test_with_prefix_joins_with_double_underscore() -> None:
    assert resolve_dataset_name("adventureworks", prefix="das") == "das__adventureworks"


def test_without_prefix_returns_source_name() -> None:
    assert resolve_dataset_name("adventureworks", prefix=None) == "adventureworks"


def test_empty_prefix_treated_as_none() -> None:
    assert resolve_dataset_name("adventureworks", prefix="") == "adventureworks"
