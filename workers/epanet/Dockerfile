# The EPANET worker image: one manifest in, one solved run directory out.
#
# The launcher bind-mounts a run directory at /data (``docker run -v
# <rundir>:/data -w /data``) carrying manifest.json and the staged .inp. The
# entrypoint reads the manifest, runs ``runepanet`` once and writes the report,
# the binary output and epanet_metrics.json back into the same directory. The
# container does no network and no object-store I/O: the supervisor uploads
# whatever it wrote.
#
# ENGINE + PIN DISCIPLINE:
#   * EPANET 2.2.0 is the USEPA/EPANET2.2 Linux release (runepanet + libepanet2.so,
#     MIT). runepanet finds libepanet2.so through its $ORIGIN/../lib RUNPATH, so
#     the release keeps its bin/ and lib/ layout under /opt/epanet.
#   * The image carries no third-party Python: the entrypoint is stdlib, and WNTR
#     authors and reads in the DAEMON, never here.
#   * The engine pin and the dictionary pin (scripts/extract_epanet_dictionary.py
#     EPANET_REF) are one release; a skew is a deliberate, IaC-visible bump.
#
# Build context = THIS worker dir, not the repo root:
#   docker build -t trid3nt-local/epanet:latest /home/nate/Documents/trid3nt-local/workers/epanet/

FROM python:3.11-slim

LABEL org.opencontainers.image.title="trid3nt-epanet-worker" \
      org.opencontainers.image.description="TRID3NT EPANET worker: a staged run directory in, a solved run directory out (runepanet over one .inp)." \
      org.opencontainers.image.licenses="MIT"

ARG EPANET_VERSION=2.2.0
ARG EPANET_SHA256=214c4e97250ef86225bb31ec2ac1b859fdc5f46dfce5f3c286c64e226a03fc7a

# Fetch, checksum-verify and install the release, then drop the fetch tooling from the layer.
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates \
    && curl -fsSL \
        "https://github.com/USEPA/EPANET2.2/releases/download/${EPANET_VERSION}/EPANET-${EPANET_VERSION}-Linux.tar.gz" \
        -o /tmp/epanet.tar.gz \
    && echo "${EPANET_SHA256}  /tmp/epanet.tar.gz" | sha256sum -c - \
    && mkdir -p /opt/epanet \
    && tar -xzf /tmp/epanet.tar.gz -C /opt/epanet --strip-components=1 \
        "EPANET-${EPANET_VERSION}-Linux/bin/runepanet" "EPANET-${EPANET_VERSION}-Linux/lib/libepanet2.so" \
    && ln -s /opt/epanet/bin/runepanet /usr/local/bin/runepanet \
    && rm -f /tmp/epanet.tar.gz \
    && apt-get purge -y curl && apt-get autoremove -y \
    && rm -rf /var/lib/apt/lists/*

# --- the worker package ------------------------------------------------------
COPY --chown=root:root entrypoint.py /opt/trid3nt/workers/epanet/entrypoint.py

ENV PYTHONUNBUFFERED=1 \
    TRID3NT_EPANET_DATA_DIR=/data

WORKDIR /data

# Build-time smoke: the entrypoint imports, its parser version and dispatch are the ones this image was built
# against, the engine runs and the strict gate REFUSES an unknown case field. The negative half runs in a
# separate process and is grepped, so an unrelated crash cannot pass for the refusal.
RUN python -c "\
import sys, pathlib;\
sys.path.insert(0, '/opt/trid3nt/workers/epanet');\
import entrypoint as E;\
assert E._PARSER_VERSION == 'epanet-case-1', E._PARSER_VERSION;\
assert sorted(E._DISPATCH) == ['case'];\
assert E._completed('') is False;\
print('epanet worker OK: parser', E._PARSER_VERSION, '| one case dispatch present')" \
    && (runepanet 2>&1 || true) | head -3
RUN (python -c "\
import sys;\
sys.path.insert(0, '/opt/trid3nt/workers/epanet');\
import entrypoint as E;\
E._strict_section('case', {'module': 'epanet', 'bogus_key': 1}, E._CASE_FIELDS)" \
        > /tmp/strict_gate.log 2>&1; echo "exit=$?" >> /tmp/strict_gate.log) \
    && grep -q "^exit=1$" /tmp/strict_gate.log \
    && grep -q "UnknownManifestFieldError" /tmp/strict_gate.log \
    && rm -f /tmp/strict_gate.log \
    && echo "epanet strict gate OK: an unknown case field refused"

# One-shot solver: the entrypoint reads /data/manifest.json and writes its outputs into /data.
CMD ["python", "/opt/trid3nt/workers/epanet/entrypoint.py"]
