# `trid3nt_contracts/` - the types that cross a boundary

One definition per shape, imported everywhere it is used, so the plugin, the
daemon and the workers cannot disagree about what a message is. Every model
subclasses `ContractModel`; ids are ULIDs. A shape here is the contract - a
consumer branches on its discriminator rather than on a string it recognised.

## Files

| file | what it is |
| --- | --- |
| `__init__.py` | The package door: every contract, one import away. |
| `auth.py` | The two envelopes of the connect handshake. |
| `case.py` | The Case persistence envelopes; `case_id` IS the project id. |
| `chart_contracts.py` | The chart-emission envelope and its Vega-Lite wire format. |
| `collections.py` | The document-store collection schemas. |
| `common.py` | The primitives every other contract builds on: ids, timestamps, the base model. |
| `coverage.py` | What a source covers and the ranked list a slot's match makes of it: `Coverage`, `SourceChoice`, `SourceOption`. |
| `execution.py` | The solver-execution shapes: setup, handle, result, and `LayerURI`. |
| `export_schemas.py` | Render every contract's JSON Schema into `contracts/schemas`, idempotently. |
| `gate_spec.py` | The declarative confirm-gate metadata a gated tool carries. |
| `message.py` | The adapters' message IR: `Message`, `Part`, `ToolCall`, `ToolResponse`, `ToolDeclaration`. |
| `payload_warning.py` | The payload-warning envelope and its confirmation. |
| `processing_contracts.py` | The session processing pair - a request the plugin runs in QGIS and its response - and the code approval card in front of a code request. |
| `py.typed` | The marker that says these annotations are shipped. |
| `secrets.py` | The per-Case secret envelopes; `secret-add` is the only one that carries key material. |
| `source_spec.py` | `SourceSpec` - the generic data-router source specification, as data. |
| `template_file.py` | `TemplateFile` - a template as one yaml document of values, outputs and search text. |
| `tool_registry.py` | `AtomicToolMetadata` - what every registered tool declares. |
| `ws.py` | The WebSocket protocol: the shared envelope and every message payload. |
