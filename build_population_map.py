from pathlib import Path

import geopandas as gpd
import matplotlib.pyplot as plt
import rasterio
from rasterio.mask import mask
from shapely.geometry import mapping

#  File locations

BASE_DIR = Path(__file__).resolve().parent

POPULATION_FILE = BASE_DIR / "data" / "gis" / "mwi_pop.tif"
BOUNDARY_FILE = BASE_DIR / "data" / "gis" / "mwi_admin_boundaries.geojson"

OUTPUT_DIR = BASE_DIR / "data" / "gis" / "outputs"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)



# 2. Read administrative boundaries


print("Reading Malawi administrative boundaries...")

boundaries = gpd.read_file(BOUNDARY_FILE)



# 3. Calculate population within each district


print("Calculating population by district...")

population_values = []

with rasterio.open(POPULATION_FILE) as raster:

    for _, district in boundaries.iterrows():

        geometry = [mapping(district.geometry)]

        population_data, _ = mask(
            raster,
            geometry,
            crop=True,
            filled=False
        )

        population_values.append(float(population_data.sum()))


boundaries["population"] = population_values



# 4. Calculate district area and population density


print("Calculating district areas and population density...")

# Reproject to UTM Zone 36S so area is calculated in metres
metric_boundaries = boundaries.to_crs("EPSG:32736")

boundaries["area_km2"] = (
    metric_boundaries.geometry.area / 1_000_000
)

boundaries["population_density"] = (
    boundaries["population"] / boundaries["area_km2"]
)



# 5. Save district results to CSV


results = boundaries[
    [
        "adm1nm",
        "adm2nm",
        "adm2cd",
        "population",
        "area_km2",
        "population_density",
    ]
].copy()

results.columns = [
    "region",
    "district",
    "district_code",
    "population",
    "area_km2",
    "population_density",
]

results["population"] = results["population"].round().astype(int)
results["area_km2"] = results["area_km2"].round(2)
results["population_density"] = results["population_density"].round(1)

csv_file = OUTPUT_DIR / "malawi_district_population.csv"

results.to_csv(csv_file, index=False)

print(f"Saved district results to: {csv_file}")



# 6. Prepare map boundaries


map_boundaries = boundaries.to_crs("EPSG:32736")

# Exclude the special administrative area from district maps.
# Retain it in the CSV and underlying geographical data.

district_maps = map_boundaries[
    map_boundaries["adm2cd"] != "MWI004XXX"
].copy()



# 7. Function to create a choropleth map


def create_map(column, title, legend_label, filename):

    fig, ax = plt.subplots(figsize=(9, 10))

    district_maps.plot(
        column=column,
        cmap="YlOrRd",
        linewidth=0.5,
        edgecolor="#555555",
        legend=True,
        legend_kwds={
            "label": legend_label,
            "shrink": 0.7,
        },
        ax=ax,
    )

    # Add district names
    for _, district in district_maps.iterrows():

        point = district.geometry.representative_point()

        ax.annotate(
            district["adm2nm"],
            xy=(point.x, point.y),
            ha="center",
            va="center",
            fontsize=5.5,
        )

    ax.set_title(title, fontsize=15, pad=15)
    ax.set_axis_off()

    fig.savefig(
        OUTPUT_DIR / filename,
        dpi=200,
        bbox_inches="tight",
    )

    plt.close(fig)

    print(f"Created map: {OUTPUT_DIR / filename}")



# 8. Create population map


print("\nCreating population map...")

create_map(
    column="population",
    title="Malawi: Estimated Population by District (2025)",
    legend_label="Estimated population",
    filename="malawi_population_map.png",
)



# 9. Create population density map


print("\nCreating population density map...")

create_map(
    column="population_density",
    title="Malawi: Population Density by District (2025)",
    legend_label="People per km²",
    filename="malawi_population_density_map.png",
)



# 10. Display results


print("\nPopulation density by district")

print(
    results.sort_values(
        "population_density",
        ascending=False
    ).to_string(index=False)
)

print("\nAll outputs created successfully!")

# 11. Create GeoJSON for the interactive web map


print("\nCreating district GeoJSON for interactive map...")

# Start with the district boundaries and their identifying fields
map_data = boundaries[
    ["adm1nm", "adm2nm", "adm2cd", "geometry"]
].copy()

# Join the calculated population figures using the district code
map_data = map_data.merge(
    results[
        [
            "district_code",
            "population",
            "area_km2",
            "population_density",
        ]
    ],
    left_on="adm2cd",
    right_on="district_code",
    how="left",
    validate="one_to_one",
)

# Exclude the special administrative area from the map
map_data = map_data[
    map_data["adm2cd"] != "MWI004XXX"
].copy()

# Remove the duplicate district code column
map_data = map_data.drop(columns=["district_code"])

# Rename fields to make them easier to use in the web map
map_data = map_data.rename(
    columns={
        "adm1nm": "region",
        "adm2nm": "district",
        "adm2cd": "district_code",
    }
)

# Ensure the map uses latitude/longitude coordinates
map_data = map_data.to_crs("EPSG:4326")

# Check that every district has population data
if map_data["population"].isna().any():
    raise ValueError("Some districts are missing population data!")

# Save the GeoJSON
geojson_file = OUTPUT_DIR / "malawi_districts.geojson"

map_data.to_file(
    geojson_file,
    driver="GeoJSON",
)

print(f"Created interactive map data: {geojson_file}")
print(f"Number of districts: {len(map_data)}")



# 12. Align population raster with malaria raster


import rasterio
import numpy as np
from rasterio.windows import Window
from affine import Affine

print("\nCreating population raster aligned with malaria data...")

population_path = BASE_DIR / "data" / "gis" / "mwi_pop.tif"
malaria_path = BASE_DIR / "data" / "gis" / "malaria" / "malawi_pfpr_2025.tif"

aligned_population_path = OUTPUT_DIR / "malawi_population_aligned_to_pfpr.tif"
common_malaria_path = OUTPUT_DIR / "malawi_pfpr_2025_common.tif"

with rasterio.open(population_path) as pop_src, \
     rasterio.open(malaria_path) as malaria_src:

    # The population grid should be 5 times finer
    scale_x = round(malaria_src.res[0] / pop_src.res[0])
    scale_y = round(abs(malaria_src.res[1] / pop_src.res[1]))

    if scale_x != 5 or scale_y != 5:
        raise ValueError("Unexpected raster resolution relationship.")

    # Exclude the westernmost malaria column
    malaria_window = Window(
        col_off=1,
        row_off=0,
        width=malaria_src.width - 1,
        height=malaria_src.height
    )

    malaria_data = malaria_src.read(window=malaria_window)

    common_transform = (
        malaria_src.transform * Affine.translation(1, 0)
    )

    # Find the corresponding starting population cell
    col_start = round(
        (common_transform.c - pop_src.transform.c)
        / pop_src.transform.a
    )

    row_start = round(
        (common_transform.f - pop_src.transform.f)
        / pop_src.transform.e
    )

    # Expected population dimensions
    target_height = malaria_src.height * scale_y
    target_width = (malaria_src.width - 1) * scale_x

    # Check that the population raster covers the required area
    if row_start < 0 or col_start < 0:
        raise ValueError("Population raster starts too far south or west.")

    if row_start + target_height > pop_src.height:
        raise ValueError("Population raster does not cover required rows.")

    if col_start + target_width > pop_src.width:
        raise ValueError("Population raster does not cover required columns.")

    # Check that the fine and coarse grids align
    expected_x = pop_src.transform.c + col_start * pop_src.res[0]
    #expected_y = pop_src.transform.f + row_start * pop_src.res[1]
    expected_y = pop_src.transform.f + row_start * pop_src.transform.e

    if abs(expected_x - common_transform.c) > 0.000001:
        raise ValueError("Population and malaria grids do not align horizontally.")

    if abs(expected_y - common_transform.f) > 0.000001:
        raise ValueError("Population and malaria grids do not align vertically.")

    # Read the matching population area
    population_window = Window(
        col_off=col_start,
        row_off=row_start,
        width=target_width,
        height=target_height
    )

    population_data = pop_src.read(
        1,
        window=population_window,
        masked=True
    )

    # Treat NoData cells as zero for summing.
    # Track valid cells so entirely missing blocks remain NoData.
    valid_cells = (~np.ma.getmaskarray(population_data)).astype(np.uint8)

    population_values = population_data.filled(0).astype(np.float64)

    # Group each 5 x 5 block into one malaria-sized cell
    population_values = population_values.reshape(
        malaria_src.height,
        scale_y,
        malaria_src.width - 1,
        scale_x
    )

    valid_cells = valid_cells.reshape(
        malaria_src.height,
        scale_y,
        malaria_src.width - 1,
        scale_x
    )

    # Sum the 25 population cells in each block
    aggregated_population = population_values.sum(axis=(1, 3))

    valid_counts = valid_cells.sum(axis=(1, 3))

    # Mark blocks with no valid population cells as NoData
    output_nodata = -99999.0

    aggregated_population[valid_counts == 0] = output_nodata

    # Save the aggregated population raster
    population_profile = pop_src.profile.copy()

    population_profile.update(
        driver="GTiff",
        height=malaria_src.height,
        width=malaria_src.width - 1,
        count=1,
        dtype="float32",
        crs=malaria_src.crs,
        transform=common_transform,
        nodata=output_nodata,
        compress="lzw"
    )

    with rasterio.open(
        aligned_population_path,
        "w",
        **population_profile
    ) as dst:
        dst.write(aggregated_population.astype("float32"), 1)

    # Save the matching cropped malaria raster
    malaria_profile = malaria_src.profile.copy()

    malaria_profile.update(
        height=malaria_src.height,
        width=malaria_src.width - 1,
        transform=common_transform,
        compress="lzw"
    )

    with rasterio.open(
        common_malaria_path,
        "w",
        **malaria_profile
    ) as dst:
        dst.write(malaria_data)

print("Created aligned population raster:", aligned_population_path)
print("Created common malaria raster:", common_malaria_path)

# Check the outputs
with rasterio.open(aligned_population_path) as pop_check, \
     rasterio.open(common_malaria_path) as malaria_check:

    print("\nAlignment check:")
    print("Population shape:", pop_check.shape)
    print("Malaria shape:", malaria_check.shape)
    print("Population resolution:", pop_check.res)
    print("Malaria resolution:", malaria_check.res)
    print("Population bounds:", pop_check.bounds)
    print("Malaria bounds:", malaria_check.bounds)

    if pop_check.shape != malaria_check.shape:
        raise ValueError("Output raster shapes do not match.")

    if pop_check.transform != malaria_check.transform:
        raise ValueError("Output raster transforms do not match.")

    print("\nSUCCESS: Population and malaria rasters are aligned!")



# 13. Calculate population-weighted malaria prevalence by district


import numpy as np
import pandas as pd
import rasterio
from rasterio.mask import mask
from shapely.geometry import mapping

print("\nCalculating population-weighted malaria prevalence by district...")

common_malaria_path = OUTPUT_DIR / "malawi_pfpr_2025_common.tif"

prevalence_csv = OUTPUT_DIR / "malawi_district_prevalence.csv"

prevalence_results = []

with rasterio.open(POPULATION_FILE) as pop_src, \
     rasterio.open(common_malaria_path) as malaria_src:

    # The malaria grid should be five times coarser
    scale_x = round(malaria_src.res[0] / pop_src.res[0])
    scale_y = round(abs(malaria_src.res[1] / pop_src.res[1]))

    if scale_x != 5 or scale_y != 5:
        raise ValueError("Unexpected raster resolution relationship.")

    # Find where the common malaria grid begins
    col_start = round(
        (malaria_src.transform.c - pop_src.transform.c)
        / pop_src.transform.a
    )

    row_start = round(
        (malaria_src.transform.f - pop_src.transform.f)
        / pop_src.transform.e
    )

    # Read malaria prevalence and uncertainty bands
    pfpr = malaria_src.read(1, masked=True)
    lci = malaria_src.read(3, masked=True)
    uci = malaria_src.read(4, masked=True)

    malaria_height, malaria_width = malaria_src.shape

    # Process each district separately
    for _, district in boundaries.iterrows():

        print("Processing:", district["adm2nm"])

        # Clip the original 1 km population raster to this district
        population_clip, clip_transform = mask(
            pop_src,
            [mapping(district.geometry)],
            crop=True,
            filled=False
        )

        population_clip = population_clip[0]

        population_values = population_clip.filled(0).astype(
            np.float64
        )

        population_mask = np.ma.getmaskarray(population_clip)

        # Find the position of this clipped raster within
        # the original population raster
        clip_row_start = round(
            (clip_transform.f - pop_src.transform.f)
            / pop_src.transform.e
        )

        clip_col_start = round(
            (clip_transform.c - pop_src.transform.c)
            / pop_src.transform.a
        )

        # Work out which malaria cell each population cell belongs to
        local_rows, local_cols = np.indices(
            population_values.shape
        )

        global_rows = clip_row_start + local_rows
        global_cols = clip_col_start + local_cols

        malaria_rows = (
            global_rows - row_start
        ) // scale_y

        malaria_cols = (
            global_cols - col_start
        ) // scale_x

        # Identify population cells inside the common analysis area
        in_common_area = (
            (malaria_rows >= 0)
            & (malaria_rows < malaria_height)
            & (malaria_cols >= 0)
            & (malaria_cols < malaria_width)
        )

        # Clip indices to valid array positions before lookup
        safe_rows = np.clip(
            malaria_rows, 0, malaria_height - 1
        )

        safe_cols = np.clip(
            malaria_cols, 0, malaria_width - 1
        )

        # Assign the corresponding malaria values to each
        # of the finer population cells
        pfpr_values = pfpr[
            safe_rows, safe_cols
        ].filled(np.nan)

        lci_values = lci[
            safe_rows, safe_cols
        ].filled(np.nan)

        uci_values = uci[
            safe_rows, safe_cols
        ].filled(np.nan)

        # Only use cells with valid population and prevalence data
        valid_population = (
            ~population_mask
            & in_common_area
            & np.isfinite(population_values)
            & (population_values > 0)
        )

        valid_pfpr = (
            valid_population
            & np.isfinite(pfpr_values)
        )

        valid_lci = (
            valid_population
            & np.isfinite(lci_values)
        )

        valid_uci = (
            valid_population
            & np.isfinite(uci_values)
        )

        # Calculate weighted averages
        def weighted_average(values, valid):

            weights = population_values[valid]
            selected_values = values[valid]

            if len(weights) == 0 or weights.sum() == 0:
                return np.nan

            return float(
                np.sum(selected_values * weights)
                / np.sum(weights)
            )

        prevalence = weighted_average(
            pfpr_values, valid_pfpr
        )

        prevalence_lci = weighted_average(
            lci_values, valid_lci
        )

        prevalence_uci = weighted_average(
            uci_values, valid_uci
        )

        population_used = float(
            population_values[valid_pfpr].sum()
        )

        prevalence_results.append({
            "region": district["adm1nm"],
            "district": district["adm2nm"],
            "district_code": district["adm2cd"],
            "population_in_analysis_area": round(population_used),
            "prevalence": prevalence,
            "prevalence_pct": (
                prevalence * 100
                if np.isfinite(prevalence) else np.nan
            ),
            "prevalence_lci": prevalence_lci,
            "prevalence_uci": prevalence_uci,
            "valid_population_cells": int(valid_pfpr.sum()),
        })


# Convert results into a DataFrame
prevalence_df = pd.DataFrame(prevalence_results)

# Round values for a readable CSV
for column in [
    "prevalence",
    "prevalence_pct",
    "prevalence_lci",
    "prevalence_uci",
]:
    prevalence_df[column] = prevalence_df[column].round(4)

# Save the district prevalence results
prevalence_df.to_csv(
    prevalence_csv,
    index=False
)

print("\nSaved district prevalence results:")
print(prevalence_csv)

print("\nMalaria prevalence by district:")
print(
    prevalence_df[
        [
            "district",
            "population_in_analysis_area",
            "prevalence_pct",
            "valid_population_cells",
        ]
    ].sort_values(
        "prevalence_pct",
        ascending=False
    ).to_string(index=False)
)

# Add prevalence information to the interactive map GeoJSON
prevalence_map_fields = prevalence_df[
    [
        "district_code",
        "prevalence",
        "prevalence_pct",
        "prevalence_lci",
        "prevalence_uci",
        "population_in_analysis_area",
    ]
]

map_data = map_data.merge(
    prevalence_map_fields,
    on="district_code",
    how="left",
    validate="one_to_one",
)

# Save the updated GeoJSON with all three map datasets
geojson_file = OUTPUT_DIR / "malawi_districts.geojson"

map_data.to_file(
    geojson_file,
    driver="GeoJSON",
)

print("\nUpdated interactive district GeoJSON:")
print(geojson_file)

print("\nSUCCESS: District malaria prevalence calculations completed!")
