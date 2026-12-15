"""The SDK's ranker keeps its deterministic lexical and fusion rules."""
import pytest
from trid3nt.assist.retrieval import (
    CorpusFormatError, _lexical_reinforcement, _read_corpus_yaml, _reciprocal_rank_fusion, _tokenize,
)


def test_tokenization_and_rank_fusion():
    assert _tokenize("Flood-Zones in Lee County") == ["flood", "zones", "in", "lee", "county"]
    assert _tokenize(None) == []
    fused = _reciprocal_rank_fusion([[5, 2, 0, 7, 9], [2, 9, 0, 5, 7]], k=60)
    assert fused[0][0] == 2
    assert _reciprocal_rank_fusion([], k=60) == []
    assert [name for name, _ in _reciprocal_rank_fusion([[3, 1, 4]], k=60)] == [3, 1, 4]


def test_lexical_reinforcement_lifts_only_the_champion():
    fused = [(1, 0.040), (0, 0.028), (2, 0.027)]
    assert [name for name, _ in _lexical_reinforcement(fused, [0, 1, 2], k=60)] == [0, 1, 2]
    assert _lexical_reinforcement(fused, [], k=60) == fused


def test_malformed_corpus_is_refused(tmp_path):
    path = tmp_path / "bad.yaml"
    path.write_text("some_entry:\n- Bad Phrasing: unquoted colon\n")
    with pytest.raises(CorpusFormatError) as error:
        _read_corpus_yaml(path)
    assert str(path) in str(error.value) and "some_entry" in str(error.value)
    assert _read_corpus_yaml(tmp_path / "absent.yaml") == {}
