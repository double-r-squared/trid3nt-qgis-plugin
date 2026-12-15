# Mesh templates

Each YAML file declares a mesher, its recipe values, its ordered operations and discovery text. References name model inputs.

| File | Recipe |
| --- | --- |
| `channel.yaml` | Unstructured channel mesh sized near river lines. |
| `coast.yaml` | Unstructured coastal mesh sized near shore. |
| `nested_coast.yaml` | Nested grid refined over a source, approach and coast. |
| `nested_domain.yaml` | Nested grid refined over the domain and coast. |
| `triangles.yaml` | Triangular mesh with the bed attached. |
