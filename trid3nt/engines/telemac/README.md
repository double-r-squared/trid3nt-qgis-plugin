# `engines/telemac/` - the TELEMAC engine

The template and bare-module entry points share the solver launcher, diagnostics
and typed failures. The three subtrees hold `modules/` the wrappers, the module inputs their keywords are
read out of, the tables of what each writes and the primitive set that reads it,
`authoring/` the run directory the box receives, `helpers/` the
pure physics more than one template's run derives a number from. The templates over them are in `trid3nt/templates/telemac/`: a template is ONE yaml file of what is
passed in (values, outputs and its search text); the bare models (`telemac2d`, `telemac3d`, `artemis`,
`tomawac`) are `Declared` rows in `bare.py` with their search text in `entries.yaml`, and `bare.py` also holds
the interfaces a template's values are assigned on and the named mesh recipes it chooses among.

A template writes no plan. It assigns the module's own raw keywords, the data chain it consumes, a named
mesh recipe and the reads it PLACES on the solved run, and the interface hands them to the door - which fills the
sheet, holds it for review, runs it, and publishes every variable the module's
own table says the run wrote, the placed reads beside them. Every question this
engine answers is one of those, so the plan language is gone from the tree and
the worker authors nothing. Its prose - how the question is found and what it is
not for - is the yaml's `search` block, rendered into the tool's docstring at
registration; the values carry none of it.

## Mesh checks

A template that supplies discharge needs a liquid boundary. A mesh with none
refuses as `TELEMAC_STAGED_NO_LIQUID_BOUNDARY` before TELEMAC starts. The staged
deck also checks explicitly prescribed flow, elevation and liquid-boundary files.
PARTEL assigns each horizontal element to one rank and shares interface nodes.
A run requesting more ranks than horizontal elements refuses as
`TELEMAC_STAGED_PARTITION_TOO_SMALL`, with its element, node and rank counts.
[TELEMAC v9.0.0 PARTEL source](https://gitlab.pam-retd.fr/otm/telemac-mascaret/-/blob/v9.0.0/sources/utils/partel/partel.F)

## Files

| file | what it is |
| --- | --- |
| `__init__.py` | The package door. |
| `bare.py` | Author and solve native decks for the exposed modules from stated keywords or supplied steering files. |
| `engine.py` | Everything the shared executor cannot know: the launch line and the declared network, the verdict on an exit, the metrics file, and the one run path every template dispatches through. |
| `progress.py` | The pure parser of one listing line into the step the engine states, against the totals the run's own deck states. |
| `diagnostics.py` | The parser `read_run_diagnostics` dispatches a TELEMAC run to: completion extras, and the volume closure read off the listing through `modules/listing.py`. |
| `errors.py` | The engine's typed failures - a run that could not be acquired, settled, staged, solved or read - each carrying the code the envelope renders and none named for a question. |
| `workflow.py` | The fill/run door a template hands its declarations to - stating a settle step of its own, or letting the workflow build every stage from the declared domain, bed and boundary-run slots - and `TelemacWorkflow`, the two facts the skeleton records a run of this engine under. |

## Subfolders

| folder | what it is |
| --- | --- |
| `modules/` | One wrapper per exposed module - its module input, its composites, the table of what it writes and the primitive set that reads it, and nothing that opines - plus the sheet a body fills, the two acts on it, fill and run, and the listing reads the primitives share. See its own map. |
| `authoring/` | Everything the box receives: the stages that settle a run against its accepted mesh, the serializer that writes the steering format, the DAMOCLES parse that gates it, and the engine input files a run authors - the oil module's. See its own map. |
| `helpers/` | The pure physics and numerics: the CFL step and the solve-time estimate, uniform flow, the saturation relations. See its own map. |
