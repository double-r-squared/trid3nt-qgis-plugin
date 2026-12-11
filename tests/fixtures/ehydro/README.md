# ehydro

Recorded 2026-11-12 from the USACE eHydro survey ZIPs (the `sourcedatalocation` of each survey in the
`eHydro_Survey_Data` FeatureServer layer 0 index), nothing edited but the heads taken:

- `<id>.XML` - the package's own metadata member, read out of the ZIP with `zipfile.ZipFile(...).read(name)`.
- `<id>_SurveyPoint_head20.fgb` - the first 20 rows of the package's `SurveyPoint` feature class,
  `pyogrio.read_dataframe(gdb, layer="SurveyPoint", max_features=20)` written with `pyogrio.write_dataframe`
  (its CRS carried).
- `MO_11_OMM_20260415_CS_606_614_FULL_head300.XYZ` - `head -300` of the package's `_FULL.XYZ`.

Packages: MO_11_OMM_20260415_CS_606_614 (CENWO, blank datum, `_FULL.XYZ` stated NAVD88),
MO_10_OML_20260930_CS_517 (CENWO, blank datum, no elevation file stated), MO_01_LMR_20260902_CS_58_0_59_0_SORT
(CENWK, `mllw` against depths below the water surface), SP_01_SPH_20261015_CS_2026_180_HF and CB_23_CR3_20261110_CS
(tidal, MLLW in both places), TB_01_CFL_20261110_AD_TAULAR_CREEK (CESAM, NAVD 1988 coded, Z counted from a 0.0 ft normal pool),
MO_11_OMM_20240507_CS_609_617_5 (CENWO, blank datum, depths on the date of survey, no `_FULL.XYZ`; recorded 2026-11-15).

`missouri_omaha_survey_footprints.fgb` - the two `part = 'survey'` rows (the packages' own footprint polygons) of what
`usace.ehydro.survey_data` returned over the box [-95.945, 41.19, -95.895, 41.265] on 2026-11-16 (cache key
f89d0cfbd71a6b771970ca86738cb017): MO_11_OMM_20260416_CS_614_621 and MO_11_OMM_20260415_CS_606_614; the 28279 sounding rows left out.

`WR_03_WR3_20260218_CS.XML` and `WR_03_WR3_20260218_CS_SurveyPoint_head60.fgb` - recorded 2026-12-10 from the CENWP Willamette River package
`WR_03_WR3_20260218_CS` (every point states `CRD` and `usSurveyFoot`, in NAD83 Oregon North feet; its XML states "CRD is 5.28 feet above the North American
Vertical Datum of 1988"): the package's metadata member and the first 60 rows of its `SurveyPoint` class, nothing edited.
