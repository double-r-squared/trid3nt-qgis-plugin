"""The tool contract carries only metadata read by the system."""

from trid3nt_contracts.tool_registry import AtomicToolMetadata


def test_removed_hints_are_not_contract_fields():
    assert not {'read_only_hint', 'open_world_hint', 'destructive_hint', 'idempotent_hint',
                'supports_global_query'} & set(AtomicToolMetadata.model_fields)
