# The OpenQuake worker image: one staged run directory with a job.ini in, one solved run directory out.
#
# The launcher bind-mounts a run directory at /data (``docker run -v
# <rundir>:/data -w /data``) carrying manifest.json, the job.ini and every file it names. The entrypoint
# reads the manifest, runs ``oq run job.ini`` once with CSV export into the run directory and writes
# openquake_metrics.json beside the exports. The container does no network and no object-store I/O: the
# supervisor uploads whatever it wrote.
#
# ENGINE + PIN DISCIPLINE:
#   * The engine is GEM's official image, unmodified, at the LTS 3.23 release 3.23.5, pinned by digest. This
#     layer adds the entrypoint and the container user and nothing else; the engine tree is not touched.
#   * The base image runs as uid 1000 (openquake) with ENTRYPOINT ["/bin/bash", "-c"]. A rootless docker
#     daemon maps that uid to a sub-uid that cannot write the bind-mounted run directory, so the worker runs as
#     the container's root (the host user under rootless docker), as every other worker here does. The base
#     entrypoint is cleared so CMD is the command.
#   * HOME is a scratch directory: the engine keeps its calculation database and datastore under ~/oqdata, and
#     none of it is a product - the exports in /data are.
#   * The entrypoint is stdlib python run by the engine's own interpreter; it imports no engine module.
# A version skew here is a deliberate, IaC-visible bump (scripts/extract_openquake_dictionary.py names the
# same release).
#
# Build context = THIS worker dir, not the repo root; absolute paths:
#   docker build -t trid3nt-local/openquake:latest -f /home/nate/Documents/trid3nt-local/workers/openquake/Dockerfile /home/nate/Documents/trid3nt-local/workers/openquake

FROM openquake/engine:3.23.5@sha256:938dede8041ed7f23f7ea07cdab1cc2181b2a13b0fc185bd85f80b2f5c1b0ef3

LABEL org.opencontainers.image.title="trid3nt-openquake-worker" \
      org.opencontainers.image.description="TRID3NT OpenQuake worker: a staged run directory with a job.ini in, a solved run directory out (oq run over the job, CSV export)." \
      org.opencontainers.image.licenses="AGPL-3.0"

USER root
ENTRYPOINT []

# --- the worker package ------------------------------------------------------
COPY --chown=root:root entrypoint.py /opt/trid3nt/workers/openquake/entrypoint.py

ENV PYTHONUNBUFFERED=1 \
    HOME=/tmp/oqhome \
    OQ_DISTRIBUTE=no \
    TRID3NT_OPENQUAKE_DATA_DIR=/data

WORKDIR /data

# Build-time smoke: the entrypoint imports under the engine's interpreter, its parser version and dispatch are the
# ones this image was built against, the engine reports the pinned release and the strict gate REFUSES an unknown
# case field. The negative half runs in a separate process and is grepped, so an unrelated crash cannot pass for
# the refusal.
RUN mkdir -p "$HOME" && oq --version | grep -q '^3\.23\.5$' \
    && python -c "\
import sys;\
sys.path.insert(0, '/opt/trid3nt/workers/openquake');\
import entrypoint as E;\
assert E._PARSER_VERSION == 'openquake-case-1', E._PARSER_VERSION;\
assert sorted(E._DISPATCH) == ['case'];\
assert E._engine_version() == '3.23.5', E._engine_version();\
print('openquake worker OK: parser', E._PARSER_VERSION, '| engine', E._engine_version())"
RUN (python -c "\
import sys;\
sys.path.insert(0, '/opt/trid3nt/workers/openquake');\
import entrypoint as E;\
E._strict_section('case', {'module': 'openquake', 'bogus_key': 1}, E._CASE_FIELDS)" \
        > /tmp/strict_gate.log 2>&1; echo "exit=$?" >> /tmp/strict_gate.log) \
    && grep -q "^exit=1$" /tmp/strict_gate.log \
    && grep -q "UnknownManifestFieldError" /tmp/strict_gate.log \
    && rm -f /tmp/strict_gate.log \
    && echo "openquake strict gate OK: an unknown case field refused"

# One-shot solver: the entrypoint reads /data/manifest.json and writes its outputs into /data.
CMD ["python", "/opt/trid3nt/workers/openquake/entrypoint.py"]
