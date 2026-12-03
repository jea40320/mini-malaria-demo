import requests
import xml.etree.ElementTree as ET

url = "https://data.malariaatlas.org/geoserver/ows"

params = {
    "service": "WCS",
    "version": "2.0.1",
    "request": "GetCapabilities",
}

print("Connecting to MAP raster service...")

response = requests.get(url, params=params, timeout=60)
response.raise_for_status()

root = ET.fromstring(response.content)

print("\nSearching raster coverage identifiers...\n")

found = 0

for element in root.iter():
    tag = element.tag.split("}")[-1]

    if tag.lower() in ("coverageid", "identifier"):
        value = (element.text or "").strip()

        if any(term in value.lower() for term in
               ("parasite", "pfpr", "pf_")):
            print(f"{tag}: {value}")
            found += 1

print(f"\nFound {found} relevant identifiers.")
print("\nRequesting details for the 2026 prevalence raster...")

coverage_id = "Malaria__202608_Global_Pf_Parasite_Rate"

params = {
    "service": "WCS",
    "version": "2.0.1",
    "request": "DescribeCoverage",
    "coverageId": coverage_id,
}

response = requests.get(url, params=params, timeout=60)

print("HTTP status:", response.status_code)

if response.ok:
    print("\nCoverage description:\n")
    print(response.text[:12000])
else:
    print(response.text[:2000])

from pathlib import Path
import geopandas as gpd
import rasterio

BASE_DIR = Path(__file__).resolve().parent

# Read Malawi boundaries to get its geographical extent
boundary_file = BASE_DIR / "data" / "gis" / "mwi_admin_boundaries.geojson"
boundaries = gpd.read_file(boundary_file)

min_lon, min_lat, max_lon, max_lat = boundaries.total_bounds

# Request the 2025 malaria prevalence raster for Malawi
coverage_id = "Malaria__202608_Global_Pf_Parasite_Rate"

params = [
    ("service", "WCS"),
    ("version", "2.0.1"),
    ("request", "GetCoverage"),
    ("coverageId", coverage_id),
    ("format", "image/tiff"),
    ("subset", f"Long({min_lon},{max_lon})"),
    ("subset", f"Lat({min_lat},{max_lat})"),
    ("subset", 'time("2025-01-01T00:00:00.000Z")'),
]

print("\nDownloading Malawi malaria prevalence raster...")

response = requests.get(url, params=params, timeout=180)

print("HTTP status:", response.status_code)
print("Response type:", response.headers.get("Content-Type"))
print("Download size:", round(len(response.content) / 1024, 1), "KB")

if response.ok and response.content[:4] in (b"II*\x00", b"MM\x00*"):
    output_dir = BASE_DIR / "data" / "gis" / "malaria"
    output_dir.mkdir(parents=True, exist_ok=True)

    output_file = output_dir / "malawi_pfpr_2025.tif"
    output_file.write_bytes(response.content)

    print(f"\nSaved raster: {output_file}")

    with rasterio.open(output_file) as raster:
        print("\nRaster details:")
        print("Width:", raster.width)
        print("Height:", raster.height)
        print("Bands:", raster.count)
        print("CRS:", raster.crs)
        print("Resolution:", raster.res)
        print("No-data:", raster.nodata)

else:
    print("\nDownload did not return a GeoTIFF.")
    print(response.text[:2000])
