"""Core workflow for extracting climate data from Google Earth Engine."""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

import ee
import geemap
import geopandas as gpd
import pandas as pd

from .datasets import CLIMATE_DATASETS, get_dataset_config


YearlyPropertyFilter = Callable[[int], dict[str, Any] | None]


def authenticate_ee(project: str | None = None, force: bool = False) -> None:
    """Authenticate and initialize the Earth Engine Python API.

    Parameters
    ----------
    project:
        Optional Google Cloud project ID. Newer Earth Engine projects often need this.
    force:
        If True, run ``ee.Authenticate()`` before initializing.
    """

    if force:
        ee.Authenticate()

    try:
        if project is None:
            ee.Initialize()
        else:
            ee.Initialize(project=project)
    except Exception:
        ee.Authenticate()
        if project is None:
            ee.Initialize()
        else:
            ee.Initialize(project=project)


def read_aoi_from_shapefile(shp_path: str):
    """Read a shapefile and convert it to an Earth Engine AOI.

    Returns
    -------
    tuple
        ``(gdf, aoi_fc, aoi)`` where ``gdf`` is the WGS84 GeoDataFrame,
        ``aoi_fc`` is the Earth Engine FeatureCollection, and ``aoi`` is the
        dissolved Earth Engine Geometry.
    """

    gdf = gpd.read_file(shp_path)

    if gdf.empty:
        raise ValueError(f"The shapefile contains no features: {shp_path}")

    if gdf.crs is None:
        raise ValueError(
            "The shapefile has no CRS. Define its CRS before using this function."
        )

    # Repair geometry before converting CRS.
    gdf["geometry"] = gdf["geometry"].buffer(0)

    # Earth Engine expects WGS84.
    gdf = gdf.to_crs(epsg=4326)

    aoi_fc = geemap.geopandas_to_ee(gdf)
    aoi = aoi_fc.geometry()

    return gdf, aoi_fc, aoi


def infer_aggregation_rule(variable: str) -> str:
    """Infer a reasonable annual aggregation rule for an unknown band.

    Water flux or accumulated-depth variables are summed. Most other climate
    variables are averaged.
    """

    sum_like_variables = {
        "ppt",
        "prcp",
        "pr",
        "precip",
        "precipitation",
        "rain",
        "rainfall",
        "eto",
        "etr",
        "pet",
        "aet",
        "et",
        "evap",
        "runoff",
    }

    if variable.lower() in sum_like_variables:
        return "sum"

    return "mean"


def merge_aggregation_rules(
    dataset_config: dict[str, Any],
    variables: list[str],
    user_aggregation_rules: dict[str, str] | None = None,
) -> dict[str, str]:
    """Merge default and user-supplied annual aggregation rules."""

    rules: dict[str, str] = {}
    default_rules = dataset_config.get("default_aggregation", {})

    for variable in variables:
        rules[variable] = default_rules.get(variable, infer_aggregation_rule(variable))

    if user_aggregation_rules is not None:
        rules.update(user_aggregation_rules)

    allowed = {"sum", "mean", "min", "max", "median"}
    invalid = {var: rule for var, rule in rules.items() if rule not in allowed}
    if invalid:
        raise ValueError(
            f"Unsupported aggregation rule(s): {invalid}. "
            "Use only 'sum', 'mean', 'min', 'max', or 'median'."
        )

    return rules


def apply_property_filters(collection: ee.ImageCollection, property_filters=None):
    """Apply simple equality property filters to an ImageCollection."""

    if property_filters is None:
        return collection

    for prop_name, prop_value in property_filters.items():
        collection = collection.filter(ee.Filter.eq(prop_name, prop_value))

    return collection


def prism_dataset_type_for_year(year: int, an81_end_year: int = 2020) -> str:
    """Return PRISM dataset_type for a year."""

    return "AN81" if year <= an81_end_year else "AN91"


def prism_yearly_property_filter(an81_end_year: int = 2020) -> YearlyPropertyFilter:
    """Create a PRISM yearly property filter function."""

    def _resolver(year: int) -> dict[str, str]:
        return {"dataset_type": prism_dataset_type_for_year(year, an81_end_year)}

    return _resolver


def apply_gridmet_temperature_conversion(
    image: ee.Image, variables: list[str]
) -> ee.Image:
    """Convert GRIDMET tmmx/tmmn from Kelvin to Celsius.

    Converted bands keep their original band names.
    """

    output = image

    for band in ["tmmx", "tmmn"]:
        if band in variables:
            converted = image.select(band).subtract(273.15).rename(band)
            output = output.addBands(converted, None, True)

    return output.copyProperties(image, image.propertyNames())


def apply_dataset_conversions(
    collection: ee.ImageCollection,
    dataset_key: str,
    variables: list[str],
    convert_gridmet_temp_to_c: bool = True,
) -> ee.ImageCollection:
    """Apply dataset-specific conversions."""

    if dataset_key == "gridmet_daily" and convert_gridmet_temp_to_c:
        collection = collection.map(
            lambda image: apply_gridmet_temperature_conversion(image, variables)
        )

    return collection


def _property_filter_to_string(filters: dict[str, Any] | None) -> str:
    if not filters:
        return "none"
    return ";".join(f"{key}={value}" for key, value in filters.items())


def build_climate_collection(
    collection_id: str,
    variables: list[str],
    start_year: int,
    end_year: int,
    dataset_key: str = "custom",
    uses_prism_dataset_type: bool = False,
    an81_end_year: int = 2020,
    property_filters: dict[str, Any] | None = None,
    yearly_property_filters: YearlyPropertyFilter | dict[int, dict[str, Any]] | None = None,
    convert_gridmet_temp_to_c: bool = True,
) -> ee.ImageCollection:
    """Build a filtered Earth Engine ImageCollection.

    For PRISM, the default behavior is to use ``dataset_type='AN81'`` up to
    ``an81_end_year`` and ``dataset_type='AN91'`` afterward.

    For other datasets that need year-specific image properties, pass
    ``yearly_property_filters`` as either a callable or a dictionary keyed by year.
    """

    base = ee.ImageCollection(collection_id).select(variables)
    base = apply_property_filters(base, property_filters)

    if uses_prism_dataset_type and yearly_property_filters is None:
        yearly_property_filters = prism_yearly_property_filter(an81_end_year)

    if yearly_property_filters is None:
        start_date = f"{start_year}-01-01"
        end_date = f"{end_year + 1}-01-01"
        collection = base.filterDate(start_date, end_date)
    else:
        yearly_collections = []

        for year in range(start_year, end_year + 1):
            if callable(yearly_property_filters):
                filters = yearly_property_filters(year)
            else:
                filters = yearly_property_filters.get(year)

            yearly_collection = base.filterDate(
                f"{year}-01-01",
                f"{year + 1}-01-01",
            )
            yearly_collection = apply_property_filters(yearly_collection, filters)
            yearly_collections.append(yearly_collection)

        collection = yearly_collections[0]
        for next_collection in yearly_collections[1:]:
            collection = collection.merge(next_collection)

    collection = apply_dataset_conversions(
        collection=collection,
        dataset_key=dataset_key,
        variables=variables,
        convert_gridmet_temp_to_c=convert_gridmet_temp_to_c,
    )

    return collection


def aggregate_collection_to_annual_image(
    collection: ee.ImageCollection,
    variables: list[str],
    aggregation_rules: dict[str, str],
    year: int,
    yearly_property_filters: YearlyPropertyFilter | dict[int, dict[str, Any]] | None = None,
) -> ee.Image:
    """Aggregate raw daily or monthly images into one annual image."""

    start_date = ee.Date.fromYMD(year, 1, 1)
    end_date = start_date.advance(1, "year")

    year_collection = collection.filterDate(start_date, end_date)

    if yearly_property_filters is None:
        filters = None
    elif callable(yearly_property_filters):
        filters = yearly_property_filters(year)
    else:
        filters = yearly_property_filters.get(year)

    source_filter = _property_filter_to_string(filters)

    annual_bands = []

    for variable in variables:
        rule = aggregation_rules.get(variable, "mean")
        selected = year_collection.select(variable)

        if rule == "sum":
            annual_band = selected.sum().rename(f"{variable}_annual")
        elif rule == "mean":
            annual_band = selected.mean().rename(f"{variable}_annual")
        elif rule == "min":
            annual_band = selected.min().rename(f"{variable}_annual")
        elif rule == "max":
            annual_band = selected.max().rename(f"{variable}_annual")
        elif rule == "median":
            annual_band = selected.median().rename(f"{variable}_annual")
        else:
            raise ValueError(
                f"Unsupported aggregation rule '{rule}' for variable '{variable}'."
            )

        annual_bands.append(annual_band)

    annual_image = ee.Image.cat(annual_bands)

    return (
        annual_image.set("year", year)
        .set("image_count", year_collection.size())
        .set("source_filter", source_filter)
        .set("system:time_start", start_date.millis())
    )


def build_annual_collection(
    raw_collection: ee.ImageCollection,
    variables: list[str],
    aggregation_rules: dict[str, str],
    start_year: int,
    end_year: int,
    uses_prism_dataset_type: bool = False,
    an81_end_year: int = 2020,
    yearly_property_filters: YearlyPropertyFilter | dict[int, dict[str, Any]] | None = None,
) -> ee.ImageCollection:
    """Create annual ImageCollection from a raw daily or monthly collection."""

    if uses_prism_dataset_type and yearly_property_filters is None:
        yearly_property_filters = prism_yearly_property_filter(an81_end_year)

    annual_images = []

    for year in range(start_year, end_year + 1):
        annual_images.append(
            aggregate_collection_to_annual_image(
                collection=raw_collection,
                variables=variables,
                aggregation_rules=aggregation_rules,
                year=year,
                yearly_property_filters=yearly_property_filters,
            )
        )

    return ee.ImageCollection.fromImages(annual_images)


def image_collection_to_raw_dataframe(
    collection: ee.ImageCollection,
    variables: list[str],
    aoi: ee.Geometry,
    scale: float,
    time_step: str,
    metadata_properties: list[str] | None = None,
) -> pd.DataFrame:
    """Convert raw daily or monthly ImageCollection to a pandas DataFrame."""

    if metadata_properties is None:
        metadata_properties = ["dataset_type", "status"]

    def image_to_feature(image):
        reduced = ee.Dictionary(
            image.reduceRegion(
                reducer=ee.Reducer.mean(),
                geometry=aoi,
                scale=scale,
                maxPixels=1e13,
                bestEffort=True,
                tileScale=4,
            )
        )

        feature_dict = {
            "date": image.date().format("YYYY-MM-dd"),
            "year": image.date().get("year"),
            "month": image.date().get("month"),
            "day": image.date().get("day"),
            "time_step": time_step,
        }

        for prop in metadata_properties:
            feature_dict[prop] = image.get(prop)

        for variable in variables:
            value = ee.Algorithms.If(
                reduced.contains(variable),
                reduced.get(variable),
                -9999,
            )
            feature_dict[variable] = value

        return ee.Feature(None, feature_dict)

    feature_collection = ee.FeatureCollection(collection.map(image_to_feature))
    raw_df = geemap.ee_to_df(feature_collection)

    if raw_df.empty:
        return raw_df

    raw_df["year"] = raw_df["year"].astype(int)
    raw_df["month"] = raw_df["month"].astype(int)
    raw_df["day"] = raw_df["day"].astype(int)
    raw_df["date"] = pd.to_datetime(raw_df["date"])

    for variable in variables:
        if variable in raw_df.columns:
            raw_df[variable] = raw_df[variable].astype(float)
            raw_df.loc[raw_df[variable] == -9999, variable] = pd.NA

    return raw_df.sort_values("date").reset_index(drop=True)


def annual_collection_to_dataframe(
    annual_collection: ee.ImageCollection,
    variables: list[str],
    aoi: ee.Geometry,
    scale: float,
) -> pd.DataFrame:
    """Convert annual ImageCollection to a pandas DataFrame."""

    def annual_image_to_feature(image):
        reduced = ee.Dictionary(
            image.reduceRegion(
                reducer=ee.Reducer.mean(),
                geometry=aoi,
                scale=scale,
                maxPixels=1e13,
                bestEffort=True,
                tileScale=4,
            )
        )

        feature_dict = {
            "year": image.get("year"),
            "image_count": image.get("image_count"),
            "source_filter": image.get("source_filter"),
        }

        for variable in variables:
            band_name = f"{variable}_annual"
            value = ee.Algorithms.If(
                reduced.contains(band_name),
                reduced.get(band_name),
                -9999,
            )
            feature_dict[band_name] = value

        return ee.Feature(None, feature_dict)

    feature_collection = ee.FeatureCollection(
        annual_collection.map(annual_image_to_feature)
    )
    annual_df = geemap.ee_to_df(feature_collection)

    if annual_df.empty:
        return annual_df

    annual_df["year"] = annual_df["year"].astype(int)
    annual_df["image_count"] = annual_df["image_count"].astype(int)

    for variable in variables:
        col = f"{variable}_annual"
        if col in annual_df.columns:
            annual_df[col] = annual_df[col].astype(float)
            annual_df.loc[annual_df[col] == -9999, col] = pd.NA

    return annual_df.sort_values("year").reset_index(drop=True)


def make_long_term_average_image(
    annual_collection: ee.ImageCollection,
    variables: list[str],
) -> ee.Image:
    """Create a long-term average image from annual images."""

    old_band_names = [f"{variable}_annual" for variable in variables]
    new_band_names = [f"{variable}_long_term_annual" for variable in variables]

    return annual_collection.mean().select(old_band_names).rename(new_band_names)


def show_long_term_map(
    long_term_image: ee.Image,
    variables: list[str],
    aoi: ee.Geometry,
    aoi_fc: ee.FeatureCollection,
    start_year: int,
    end_year: int,
    map_zoom: int = 8,
    vis_params_dict: dict[str, dict[str, Any]] | None = None,
):
    """Display an interactive geemap map for the long-term annual average image."""

    if vis_params_dict is None:
        vis_params_dict = {
            "ppt": {
                "min": 400,
                "max": 900,
                "palette": ["ffffcc", "c2e699", "78c679", "31a354", "006837"],
            },
            "prcp": {
                "min": 400,
                "max": 900,
                "palette": ["ffffcc", "c2e699", "78c679", "31a354", "006837"],
            },
            "pr": {
                "min": 400,
                "max": 900,
                "palette": ["ffffcc", "c2e699", "78c679", "31a354", "006837"],
            },
            "tmax": {
                "min": -5,
                "max": 30,
                "palette": ["313695", "74add1", "ffffbf", "f46d43", "a50026"],
            },
            "tmin": {
                "min": -15,
                "max": 15,
                "palette": ["313695", "74add1", "ffffbf", "f46d43", "a50026"],
            },
            "tmean": {
                "min": -10,
                "max": 25,
                "palette": ["313695", "74add1", "ffffbf", "f46d43", "a50026"],
            },
            "tmmx": {
                "min": -5,
                "max": 30,
                "palette": ["313695", "74add1", "ffffbf", "f46d43", "a50026"],
            },
            "tmmn": {
                "min": -15,
                "max": 15,
                "palette": ["313695", "74add1", "ffffbf", "f46d43", "a50026"],
            },
        }

    default_vis = {
        "min": 0,
        "max": 100,
        "palette": ["ffffcc", "a1dab4", "41b6c4", "2c7fb8", "253494"],
    }

    map_obj = geemap.Map()
    map_obj.centerObject(aoi_fc, map_zoom)

    for variable in variables:
        band_name = f"{variable}_long_term_annual"
        vis = vis_params_dict.get(variable, default_vis)

        map_obj.addLayer(
            long_term_image.select(band_name).clip(aoi),
            vis,
            f"{variable} long-term annual average, {start_year}-{end_year}",
        )

    map_obj.addLayer(
        aoi_fc.style(color="red", fillColor="00000000", width=2),
        {},
        "AOI boundary",
    )

    try:
        from IPython.display import display

        display(map_obj)
    except Exception:
        pass

    return map_obj


def plot_annual_timeseries(
    annual_df: pd.DataFrame,
    variables: list[str],
    start_year: int,
    end_year: int,
) -> None:
    """Plot annual time series using matplotlib."""

    import matplotlib.pyplot as plt

    for variable in variables:
        col = f"{variable}_annual"
        if col not in annual_df.columns:
            continue

        plt.figure(figsize=(10, 5))
        plt.plot(annual_df["year"], annual_df[col], marker="o", linewidth=2)
        plt.xlabel("Year")
        plt.ylabel(col)
        plt.title(f"Annual {variable}, {start_year}-{end_year}")
        plt.grid(True, alpha=0.3)
        plt.tight_layout()
        plt.show()


def save_outputs_if_requested(
    raw_df: pd.DataFrame | None,
    annual_df: pd.DataFrame | None,
    long_term_image: ee.Image | None,
    aoi: ee.Geometry,
    variables: list[str],
    start_year: int,
    end_year: int,
    scale: float,
    save_csv: bool = False,
    csv_folder: str = "climate_csv_outputs",
    csv_prefix: str = "climate_output",
    save_tiff_local: bool = False,
    local_tiff_folder: str = "climate_tiff_outputs",
    local_tiff_name: str | None = None,
    export_tiff_drive: bool = False,
    drive_folder: str = "GEE_climate_exports",
    drive_file_prefix: str = "climate_long_term_average",
) -> None:
    """Save optional CSV and GeoTIFF outputs."""

    if save_csv:
        os.makedirs(csv_folder, exist_ok=True)

        if raw_df is not None:
            raw_csv_path = os.path.join(
                csv_folder,
                f"{csv_prefix}_raw_{start_year}_{end_year}.csv",
            )
            raw_df.to_csv(raw_csv_path, index=False)
            print(f"Raw CSV saved: {raw_csv_path}")

        if annual_df is not None:
            annual_csv_path = os.path.join(
                csv_folder,
                f"{csv_prefix}_annual_{start_year}_{end_year}.csv",
            )
            annual_df.to_csv(annual_csv_path, index=False)
            print(f"Annual CSV saved: {annual_csv_path}")

    if save_tiff_local:
        if long_term_image is None:
            raise ValueError("A long_term_image is required to save a TIFF.")

        os.makedirs(local_tiff_folder, exist_ok=True)

        if local_tiff_name is None:
            var_text = "_".join(variables)
            local_tiff_name = f"long_term_annual_{var_text}_{start_year}_{end_year}.tif"

        local_tiff_path = os.path.join(local_tiff_folder, local_tiff_name)

        geemap.ee_export_image(
            long_term_image.clip(aoi),
            filename=local_tiff_path,
            scale=scale,
            region=aoi,
            file_per_band=False,
        )

        print(f"Local GeoTIFF saved: {local_tiff_path}")

    if export_tiff_drive:
        if long_term_image is None:
            raise ValueError("A long_term_image is required to export a TIFF.")

        drive_description = f"{drive_file_prefix}_{start_year}_{end_year}"

        task = ee.batch.Export.image.toDrive(
            image=long_term_image.clip(aoi),
            description=drive_description,
            folder=drive_folder,
            fileNamePrefix=drive_description,
            region=aoi,
            scale=scale,
            maxPixels=1e13,
            fileFormat="GeoTIFF",
        )
        task.start()

        print("Google Drive GeoTIFF export started.")
        print(f"Task description: {drive_description}")
        print(f"Google Drive folder: {drive_folder}")


def run_gee_climate_workflow(
    shp_path: str,
    variables: list[str] | str,
    start_year: int,
    end_year: int,
    dataset_key: str = "prism_monthly",
    collection_id: str | None = None,
    time_step: str | None = None,
    scale: float | None = None,
    aggregation_rules: dict[str, str] | None = None,
    uses_prism_dataset_type: bool | None = None,
    an81_end_year: int = 2020,
    property_filters: dict[str, Any] | None = None,
    yearly_property_filters: YearlyPropertyFilter | dict[int, dict[str, Any]] | None = None,
    convert_gridmet_temp_to_c: bool = True,
    compute_raw: bool = True,
    compute_annual: bool = True,
    show_map: bool = False,
    show_plots: bool = False,
    map_zoom: int = 8,
    save_csv: bool = False,
    csv_folder: str = "climate_csv_outputs",
    csv_prefix: str | None = None,
    save_tiff_local: bool = False,
    local_tiff_folder: str = "climate_tiff_outputs",
    local_tiff_name: str | None = None,
    export_tiff_drive: bool = False,
    drive_folder: str = "GEE_climate_exports",
    drive_file_prefix: str | None = None,
    quiet: bool = False,
) -> dict[str, Any]:
    """Extract raw and annual climate values from Google Earth Engine.

    Parameters
    ----------
    shp_path:
        Path to a polygon shapefile.
    variables:
        One band name or a list of band names.
    start_year, end_year:
        Year range to extract.
    dataset_key:
        Built-in key. Use ``prism_monthly``, ``prism_daily``, ``daymet_daily``,
        ``gridmet_daily``, or ``custom``.
    collection_id, time_step, scale:
        Required for ``dataset_key='custom'`` unless supplied by a built-in config.
    aggregation_rules:
        Optional annual aggregation rules such as ``{'prcp': 'sum'}``.
    yearly_property_filters:
        Optional year-specific property filters for datasets that require them.
        It may be a callable like ``lambda year: {'version': 'x'}``, or a dict.
    compute_raw, compute_annual:
        By default both raw daily/monthly and annual dataframes are produced.
        For long daily periods, set ``compute_raw=False`` if extraction is slow.

    Returns
    -------
    dict
        Keys include ``raw_df``, ``annual_df``, ``raw_collection``,
        ``annual_collection``, ``long_term_image``, ``aoi_gdf``, ``aoi_fc``,
        ``aoi``, and ``map``.
    """

    if start_year > end_year:
        raise ValueError("start_year must be less than or equal to end_year.")

    if isinstance(variables, str):
        variables = [variables]
    variables = list(variables)

    if dataset_key != "custom":
        dataset_config = get_dataset_config(dataset_key)

        if collection_id is None:
            collection_id = dataset_config["collection_id"]
        if time_step is None:
            time_step = dataset_config["time_step"]
        if scale is None:
            scale = dataset_config["scale"]
        if uses_prism_dataset_type is None:
            uses_prism_dataset_type = dataset_config["uses_prism_dataset_type"]
    else:
        if collection_id is None:
            raise ValueError("For dataset_key='custom', collection_id is required.")
        if time_step is None:
            raise ValueError("For dataset_key='custom', time_step is required.")
        if scale is None:
            raise ValueError("For dataset_key='custom', scale is required.")
        if uses_prism_dataset_type is None:
            uses_prism_dataset_type = False
        dataset_config = {
            "collection_id": collection_id,
            "time_step": time_step,
            "scale": scale,
            "uses_prism_dataset_type": uses_prism_dataset_type,
            "default_aggregation": {},
        }

    final_aggregation_rules = merge_aggregation_rules(
        dataset_config=dataset_config,
        variables=variables,
        user_aggregation_rules=aggregation_rules,
    )

    if csv_prefix is None:
        csv_prefix = f"{dataset_key}_{'_'.join(variables)}"

    if drive_file_prefix is None:
        drive_file_prefix = f"{dataset_key}_{'_'.join(variables)}_long_term_annual"

    if uses_prism_dataset_type and yearly_property_filters is None:
        yearly_property_filters = prism_yearly_property_filter(an81_end_year)

    aoi_gdf, aoi_fc, aoi = read_aoi_from_shapefile(shp_path)

    raw_collection = build_climate_collection(
        collection_id=collection_id,
        variables=variables,
        start_year=start_year,
        end_year=end_year,
        dataset_key=dataset_key,
        uses_prism_dataset_type=False,
        an81_end_year=an81_end_year,
        property_filters=property_filters,
        yearly_property_filters=yearly_property_filters,
        convert_gridmet_temp_to_c=convert_gridmet_temp_to_c,
    )

    raw_df: pd.DataFrame | None = None
    annual_df: pd.DataFrame | None = None
    annual_collection = None
    long_term_image = None
    map_obj = None

    if compute_raw:
        raw_df = image_collection_to_raw_dataframe(
            collection=raw_collection,
            variables=variables,
            aoi=aoi,
            scale=scale,
            time_step=time_step,
        )

    if compute_annual:
        annual_collection = build_annual_collection(
            raw_collection=raw_collection,
            variables=variables,
            aggregation_rules=final_aggregation_rules,
            start_year=start_year,
            end_year=end_year,
            uses_prism_dataset_type=False,
            an81_end_year=an81_end_year,
            yearly_property_filters=yearly_property_filters,
        )

        long_term_image = make_long_term_average_image(
            annual_collection=annual_collection,
            variables=variables,
        )

        annual_df = annual_collection_to_dataframe(
            annual_collection=annual_collection,
            variables=variables,
            aoi=aoi,
            scale=scale,
        )

    if not quiet:
        print("Workflow completed.")
        print(f"Dataset key: {dataset_key}")
        print(f"Collection ID: {collection_id}")
        print(f"Time step: {time_step}")
        print(f"Variables: {variables}")
        print(f"Annual aggregation rules: {final_aggregation_rules}")
        if raw_df is not None:
            print(f"Raw dataframe shape: {raw_df.shape}")
        if annual_df is not None:
            print(f"Annual dataframe shape: {annual_df.shape}")

    if show_map:
        if long_term_image is None:
            raise ValueError("show_map=True requires compute_annual=True.")
        map_obj = show_long_term_map(
            long_term_image=long_term_image,
            variables=variables,
            aoi=aoi,
            aoi_fc=aoi_fc,
            start_year=start_year,
            end_year=end_year,
            map_zoom=map_zoom,
        )

    if show_plots:
        if annual_df is None:
            raise ValueError("show_plots=True requires compute_annual=True.")
        plot_annual_timeseries(
            annual_df=annual_df,
            variables=variables,
            start_year=start_year,
            end_year=end_year,
        )

    save_outputs_if_requested(
        raw_df=raw_df,
        annual_df=annual_df,
        long_term_image=long_term_image,
        aoi=aoi,
        variables=variables,
        start_year=start_year,
        end_year=end_year,
        scale=scale,
        save_csv=save_csv,
        csv_folder=csv_folder,
        csv_prefix=csv_prefix,
        save_tiff_local=save_tiff_local,
        local_tiff_folder=local_tiff_folder,
        local_tiff_name=local_tiff_name,
        export_tiff_drive=export_tiff_drive,
        drive_folder=drive_folder,
        drive_file_prefix=drive_file_prefix,
    )

    return {
        "raw_df": raw_df,
        "annual_df": annual_df,
        "raw_collection": raw_collection,
        "annual_collection": annual_collection,
        "long_term_image": long_term_image,
        "aoi_gdf": aoi_gdf,
        "aoi_fc": aoi_fc,
        "aoi": aoi,
        "map": map_obj,
        "aggregation_rules": final_aggregation_rules,
    }
