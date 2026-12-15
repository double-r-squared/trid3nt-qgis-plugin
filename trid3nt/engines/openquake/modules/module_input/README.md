# `modules/module_input/` - the module's input vocabulary

One JSON, `openquake.json`: every job.ini keyword of the pinned OpenQuake release (3.23.5), extracted by
`scripts/extract_openquake_dictionary.py` from the engine's own `OqParam` validation class and the documentation
its module docstring carries, run inside the worker image. The rows are never hand edited: the class IS the
surface, and a transcribed table would be a second answer to a question the engine already answers. A keyword the
engine documents as INTERNAL is not exposed; the input files a job names (`rupture_model_file`,
`site_model_file` ...) are the engine's `KNOWN_INPUTS` spelled with the `_file` suffix.

A row carries the keyword, its type (INTEGER, REAL, LOGICAL, STRING; ARRAY for a list; STRUCT for a dictionary
the job.ini states as a Python literal), its help as the engine documents it, the file it is written into as the
rubrique (`job.ini`), its engine default where the class states one, and the spellings its validator accepts
where they are enumerable. No row is mandatory: which keywords a calculation needs is the engine's own check, and
the workflow's refusals name the ones a scenario reads.

## Files

| file | keywords | what it is |
| --- | --- | --- |
| `openquake.json` | 194 | The whole job.ini surface of OpenQuake 3.23.5, hazard and risk. |
