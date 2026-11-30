# Pelicun flood loss engine

Pelicun 3.10.0 and SimCenter DLML 3.2 are BSD-3-Clause releases. The worker
installs both with hash-pinned Python 3.11 wheels for Linux x86_64 and
carries the Hazus v6.1 building portfolio flood data in the image.

## Staged assessment

The local solver resolves `pelicun` by name. It mounts the run directory at
`/data` with networking disabled. Its `manifest.json` names the staged files
under `case`:

```json
{
  "case": {
    "module": "pelicun",
    "asset": "asset.json",
    "demand": "demand.csv"
  },
  "outputs": ["pelicun_losses.csv", "pelicun_metrics.json", "pelicun.log"]
}
```

The asset JSON names one building's two preselected DLML curve identifiers
(`structural` and `contents`, each without the `-Cost` suffix) and a finite
`first_floor_height_ft` above the same ground reference as the demand. The
demand is a Pelicun sample CSV with one `PIH-0-1` column, a `Units` row
stating `ft`, and one finite peak inundation height above ground per
realization. A missing first-floor height refuses
`PELICUN_FIRST_FLOOR_HEIGHT_UNSTATED`.

The worker subtracts first-floor height and hands the relative depth to
Pelicun. The DLML rows specify the peak inundation height axis, its units,
the applicable archetype, and the tabulated loss ratio. Pelicun interpolates
between table points. The worker runs one assessment using the staged
realizations in order and saves Pelicun's loss sample with structural and
contents columns kept separate. The supervisor handles object-store I/O.

The engine accepts exit zero with Pelicun's `Loss calculation successful.`
marker and a nonempty loss sample. The metrics file records the versions,
realization count, component group count, and Pelicun warning count.

## Dictionary

`scripts/extract_pelicun_dictionary.py` reads the two SHA-256-pinned release
wheels. It retains Pelicun's assessment configuration schema and defaults
as shipped and takes the flood loss function IDs from DLML's Hazus v6.1
`loss_repair.csv` table. The committed dictionary is
`trid3nt/engines/pelicun/modules/module_input/pelicun.json`. New defaults
require a release source.

## Verification

The isolated image test uses a synthetic single building and depths chosen
at and between DLML table points. It reads both native loss columns and
checks the missing-height refusal. Atlantic County is a later benchmark
candidate for the SDK-side parity work. Archetype selection, NSI mapping,
valuation, authoring, module wrapper, and templates belong to later work.
