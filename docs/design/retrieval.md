# Discovery and ranking

`trid3nt.search(kind, query)` ranks one declared kind at a time: source, templates, algorithms, settings or keywords. Source rows
use source coverage and filled request parameters. Algorithm search with an input Link or Port uses the connections
layer to exclude incompatible entries. Keyword search reads the module's dictionary; settings use their own dictionary.

Entry indexes use the co-located discovery corpus and the SDK retrieval core. BM25, dense and name channels are fused
by reciprocal rank; sentence-transformers is an optional `embeddings` extra and the hashed lexical channel remains
available without it. The harness's tool index uses the same ranking core, while its tool visibility policy stays in
the harness. A cold entry index is built before ranking.
