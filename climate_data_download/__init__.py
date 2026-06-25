"""Utilities for downloading and aggregating climate data from Google Earth Engine."""

from .core import (
    aggregate_collection_to_annual_image,
    authenticate_ee,
    build_annual_collection,
    build_climate_collection,
    infer_aggregation_rule,
    make_long_term_average_image,
    read_aoi_from_shapefile,
    run_gee_climate_workflow,
)
from .datasets import CLIMATE_DATASETS, get_dataset_config, list_supported_datasets

__all__ = [
    "CLIMATE_DATASETS",
    "aggregate_collection_to_annual_image",
    "authenticate_ee",
    "build_annual_collection",
    "build_climate_collection",
    "get_dataset_config",
    "infer_aggregation_rule",
    "list_supported_datasets",
    "make_long_term_average_image",
    "read_aoi_from_shapefile",
    "run_gee_climate_workflow",
]

__version__ = "0.1.0"
