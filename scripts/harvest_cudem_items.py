"""Harvest the CUDEM tile manifest into the catalog's item index."""
from __future__ import annotations

import argparse
from pathlib import Path

import geopandas as gpd
import pandas as pd
from shapely.geometry import box

from trid3nt.sources.catalog import _catalog_dir
from trid3nt.sources.ocean.fetch_cudem.hooks import _manifest_urls, tile_box


def harvest(directory: Path) -> tuple[Path, int]:
    urls = _manifest_urls(120.0)
    boxes = [tile_box(url) for url in urls]
    if any(bounds is None for bounds in boxes):
        raise ValueError('CUDEM manifest has an unrecognized tile name')
    frame = gpd.GeoDataFrame({'id': ['fetch_cudem'] * len(boxes),
                              'footprint': [box(*bounds) for bounds in boxes]},
                             geometry='footprint', crs='EPSG:4326')
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / 'items.parquet'
    if target.exists():
        previous = gpd.read_parquet(target)
        frame = gpd.GeoDataFrame(pd.concat([previous[previous['id'] != 'fetch_cudem'], frame], ignore_index=True),
                                 geometry='footprint', crs='EPSG:4326')
    temporary = directory / 'items.parquet.tmp'
    frame.to_parquet(temporary, index=False)
    temporary.replace(target)
    return target, len(boxes)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--index-dir', type=Path, default=_catalog_dir())
    args = parser.parse_args()
    path, count = harvest(args.index_dir)
    print(f'{count} CUDEM items written to {path}')


if __name__ == '__main__':
    main()
