# Pelicun damage and loss engine

Pelicun 3.10.0 and SimCenter DLML 3.2 are BSD-3-Clause releases. The worker
installs both with hash-pinned Python 3.11 wheels for Linux x86_64 and
carries the Hazus v6.1 building portfolio flood data in the image.

## Earthquake assessment

The [case script](sdk.md#pelicun-damage-and-loss) samples the nearest site
by spherical distance inside the convex hull of the scenario sites. The
demand is the published geometric mean PGA in g at that site. Each selected
NSI point supplies its location, occupancy (`occtype` without the residential
suffix), stories (`num_story`) and structural value (`val_struct` in USD).
The script supplies the Hazus classification for each selected `fd_id`.

For an earthquake the asset JSON holds a `Buildings` map by ID and the
demand CSV pairs `fd_id` with `PGA`. The worker uses the DLML Hazus v6.1
portfolio mapping for PGA (the lifeline facility option in Pelicun's
regional simulation), grouped by occupancy for the repair consequence.
The fixed demand repeats over the library's default sample size. DS0
through DS5 are conditional damage probabilities. Cost is the mean repair
ratio times structural value. The chart sums those costs over the selection.
The result excludes contents, ground failure and variation between ground
motion fields.

## Staged flood assessment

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
candidate for the SDK-side parity work. Flood archetype selection and valuation remain separate from the earthquake assessment.
