"""Dataset registry for common Google Earth Engine climate datasets."""

from __future__ import annotations

from typing import Any


CLIMATE_DATASETS: dict[str, dict[str, Any]] = {
    "prism_monthly": {
        "collection_id": "OREGONSTATE/PRISM/ANm",
        "time_step": "monthly",
        "scale": 4638.3,
        "uses_prism_dataset_type": True,
        "default_aggregation": {
            "ppt": "sum",
            "tmean": "mean",
            "tmin": "mean",
            "tmax": "mean",
            "tdmean": "mean",
            "vpdmin": "mean",
            "vpdmax": "mean",
        },
    },
    "prism_daily": {
        "collection_id": "OREGONSTATE/PRISM/ANd",
        "time_step": "daily",
        "scale": 4638.3,
        "uses_prism_dataset_type": True,
        "default_aggregation": {
            "ppt": "sum",
            "tmean": "mean",
            "tmin": "mean",
            "tmax": "mean",
            "tdmean": "mean",
            "vpdmin": "mean",
            "vpdmax": "mean",
        },
    },
    "daymet_daily": {
        "collection_id": "NASA/ORNL/DAYMET_V4",
        "time_step": "daily",
        "scale": 1000,
        "uses_prism_dataset_type": False,
        "default_aggregation": {
            "prcp": "sum",
            "tmax": "mean",
            "tmin": "mean",
            "srad": "mean",
            "swe": "mean",
            "vp": "mean",
            "dayl": "mean",
        },
    },
    "gridmet_daily": {
        "collection_id": "IDAHO_EPSCOR/GRIDMET",
        "time_step": "daily",
        "scale": 4638.3,
        "uses_prism_dataset_type": False,
        "default_aggregation": {
            "pr": "sum",
            "tmmx": "mean",
            "tmmn": "mean",
            "rmax": "mean",
            "rmin": "mean",
            "sph": "mean",
            "srad": "mean",
            "th": "mean",
            "vs": "mean",
            "eto": "sum",
            "etr": "sum",
            "vpd": "mean",
        },
    },
}


def list_supported_datasets() -> list[str]:
    """Return the built-in dataset keys."""

    return sorted(CLIMATE_DATASETS.keys())


def get_dataset_config(dataset_key: str) -> dict[str, Any]:
    """Return the configuration for a built-in dataset key."""

    if dataset_key not in CLIMATE_DATASETS:
        raise ValueError(
            f"dataset_key '{dataset_key}' is not recognized. "
            f"Use one of {list_supported_datasets()}, or use dataset_key='custom'."
        )

    return CLIMATE_DATASETS[dataset_key]
