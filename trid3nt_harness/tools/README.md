# `tools/` - tool surfacing for the model

What puts the SDK's registered tools in front of a model: retrieval over the
corpus, the search tools, and the kwargs cleanup at the dispatch seam. The
registry itself is the SDK's (`trid3nt/tools/`).

## Files

| file | what it is |
| --- | --- |
| `__init__.py` | The package door; loads the registry first. |
| `tool_arg_normalizer.py` | Call-site kwargs cleanup, so an invented argument does not fail a call the tool could still take. |
| `tool_query_corpus.yaml` | The routing phrasings tool retrieval scores an ask against. |

## Subfolders

| folder | what it is |
| --- | --- |
| `search/` | `search_tools` ranks session tools or one entry kind. `find_sources` ranks data by class and coverage, `fetch` executes a source, and `tool_retrieval` ranks the session tools the gate reads. |
