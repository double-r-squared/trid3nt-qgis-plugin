# SWMM fixtures

- `keywords.c`, `text.h`, `enums.h`, `infil.h`, `project.c`, `report.c` - the EPA SWMM 5.2.4 solver sources
  the dictionary extractor reads (USEPA/Stormwater-Management-Model, tag v5.2.4, `src/solver/`, Public Domain),
  verbatim. The extractor's parity test builds from them and checks each against its committed SHA-256.
