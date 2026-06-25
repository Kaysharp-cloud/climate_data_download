from climate_data_download.datasets import list_supported_datasets
from climate_data_download.core import infer_aggregation_rule, merge_aggregation_rules


def test_supported_datasets_contains_expected_keys():
    keys = list_supported_datasets()
    assert "prism_monthly" in keys
    assert "prism_daily" in keys
    assert "daymet_daily" in keys
    assert "gridmet_daily" in keys


def test_infer_aggregation_rule():
    assert infer_aggregation_rule("ppt") == "sum"
    assert infer_aggregation_rule("prcp") == "sum"
    assert infer_aggregation_rule("tmax") == "mean"


def test_merge_aggregation_rules_user_override():
    config = {"default_aggregation": {"prcp": "sum", "tmax": "mean"}}
    rules = merge_aggregation_rules(
        dataset_config=config,
        variables=["prcp", "tmax"],
        user_aggregation_rules={"tmax": "max"},
    )
    assert rules == {"prcp": "sum", "tmax": "max"}
