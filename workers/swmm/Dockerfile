# The SWMM worker image: one manifest in, one solved run directory out.
#
# The launcher bind-mounts a run directory at /data (``docker run -v
# <rundir>:/data -w /data``) carrying manifest.json and the staged .inp. The
# entrypoint reads the manifest, runs ``runswmm`` once and writes the report,
# the binary output and swmm_metrics.json back into the same directory. The
# container does no network and no object-store I/O: the supervisor uploads
# whatever it wrote.
#
# ENGINE + PIN DISCIPLINE:
#   * EPA SWMM 5.2.4 (USEPA/Stormwater-Management-Model, Public Domain) ships no Linux
#     binary, so a build stage compiles the tagged source archive with CMake; the final
#     stage carries only runswmm + libswmm5.so (RUNPATH $ORIGIN) and the OpenMP runtime.
#   * The image carries no third-party Python: the entrypoint is stdlib, and PySWMM
#     authors and reads in the DAEMON, never here.
#   * The engine pin and the dictionary pin (scripts/extract_swmm_dictionary.py
#     SWMM_REF and SWMM_ARCHIVE_SHA256) are one release; a skew is a deliberate bump.
#
# Build context = THIS worker dir, not the repo root:
#   docker build -t trid3nt-local/swmm:latest -f /home/nate/Documents/trid3nt-local/workers/swmm/Dockerfile /home/nate/Documents/trid3nt-local/workers/swmm/

FROM python:3.11-slim AS build

ARG SWMM_VERSION=5.2.4
ARG SWMM_SHA256=2671c29306c6e59d94296a0a3f2173dc4e396a3a08ade18ae35dbe111b9af8b8

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates build-essential cmake \
    && curl -fsSL \
        "https://github.com/USEPA/Stormwater-Management-Model/archive/refs/tags/v${SWMM_VERSION}.tar.gz" \
        -o /tmp/swmm.tar.gz \
    && echo "${SWMM_SHA256}  /tmp/swmm.tar.gz" | sha256sum -c - \
    && mkdir -p /src && tar -xzf /tmp/swmm.tar.gz -C /src --strip-components=1 \
    && cmake -S /src -B /build -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/opt/swmm \
        -DCMAKE_INSTALL_RPATH='$ORIGIN' -DCMAKE_BUILD_WITH_INSTALL_RPATH=ON \
    && cmake --build /build --parallel \
    && cmake --install /build

FROM python:3.11-slim

LABEL org.opencontainers.image.title="trid3nt-swmm-worker" \
      org.opencontainers.image.description="TRID3NT SWMM worker: a staged run directory in, a solved run directory out (runswmm over one .inp)." \
      org.opencontainers.image.licenses="CC0-1.0"

RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=build /opt/swmm/bin/runswmm /opt/swmm/bin/libswmm5.so /opt/swmm/bin/
RUN ln -s /opt/swmm/bin/runswmm /usr/local/bin/runswmm

# --- the worker package ------------------------------------------------------
COPY --chown=root:root entrypoint.py /opt/trid3nt/workers/swmm/entrypoint.py

ENV PYTHONUNBUFFERED=1 \
    TRID3NT_SWMM_DATA_DIR=/data

WORKDIR /data

# Build-time smoke: the entrypoint imports, its parser version and dispatch are the ones this image was built
# against, the engine reports the pinned version and the strict gate REFUSES an unknown case field. The negative
# half runs in a separate process and is grepped, so an unrelated crash cannot pass for the refusal.
RUN python -c "\
import sys;\
sys.path.insert(0, '/opt/trid3nt/workers/swmm');\
import entrypoint as E;\
assert E._PARSER_VERSION == 'swmm-case-1', E._PARSER_VERSION;\
assert sorted(E._DISPATCH) == ['case'];\
assert E._verdict('') is None;\
print('swmm worker OK: parser', E._PARSER_VERSION, '| one case dispatch present')" \
    && runswmm --version | grep -q '^5.2.4$' && echo "swmm engine OK: 5.2.4"
RUN (python -c "\
import sys;\
sys.path.insert(0, '/opt/trid3nt/workers/swmm');\
import entrypoint as E;\
E._strict_section('case', {'module': 'swmm', 'bogus_key': 1}, E._CASE_FIELDS)" \
        > /tmp/strict_gate.log 2>&1; echo "exit=$?" >> /tmp/strict_gate.log) \
    && grep -q "^exit=1$" /tmp/strict_gate.log \
    && grep -q "UnknownManifestFieldError" /tmp/strict_gate.log \
    && rm -f /tmp/strict_gate.log \
    && echo "swmm strict gate OK: an unknown case field refused"

# One-shot solver: the entrypoint reads /data/manifest.json and writes its outputs into /data.
CMD ["python", "/opt/trid3nt/workers/swmm/entrypoint.py"]
