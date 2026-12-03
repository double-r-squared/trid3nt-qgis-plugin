"""The STORM composite: one value standing for the rain over a domain.

Whether the run is driven by a measured record or by a constant design rate is
the ASK's, stated where the value is; what the two become in a steering file -
the block file and the routine that reads it, or the engine's own constant
branch - is the wrapper's, once, for every template that asks the question.
"""

from __future__ import annotations

import pytest

from trid3nt.engines.telemac.modules import telemac2d as T
from trid3nt.inputs import DesignStorm, Rain


def _storm(**over):
    ask = {"rain": DesignStorm(288.0, 2.0), "tracers": 0}
    ask.update(over)
    until_s = ask.pop("until_s", 36000.0)
    return T.T2D.COMPOSITES["storm"].apply(T.Storm(**ask),
                                          {"settled": {"until_s": until_s}})


def test_a_design_rate_is_the_engines_own_constant_branch():
    keywords, files = _storm()
    assert keywords["RAIN_OR_EVAPORATION"] is True
    assert keywords["RAIN_OR_EVAPORATION_IN_MM_PER_DAY"] == pytest.approx(288.0)
    assert keywords["DURATION_OF_RAIN_OR_EVAPORATION_IN_HOURS"] == 2.0
    assert files == {}


def test_a_storm_that_outlasts_the_run_states_no_end_it_never_reaches():
    """The window exists so the recession limb appears; a storm that never stops
    inside the horizon has no window to state."""
    keywords, _files = _storm(rain=DesignStorm(288.0, 20.0), until_s=36000.0)
    assert "DURATION_OF_RAIN_OR_EVAPORATION_IN_HOURS" not in keywords


def test_a_run_with_no_tracer_states_no_rainwater_concentrations():
    """An EMPTY list is a keyword with nothing after it, which DAMOCLES reads as
    the next line's business."""
    assert "VALUES_OF_TRACERS_IN_THE_RAIN" not in _storm(tracers=0)[0]
    assert _storm(tracers=2)[0]["VALUES_OF_TRACERS_IN_THE_RAIN"] == [0.0, 0.0]


def test_a_measured_record_becomes_the_blocks_the_engine_reads_per_timestep():
    """The block assembly is the wrapper's: hourly gross millimetres in, the
    file the routine reads out."""
    keywords, files = _storm(rain=Rain.every(3600.0, [1.5, 4.0, 0.25]), until_s=18000.0)
    assert keywords["FORMATTED_DATA_FILE_1"] == T.HYETOGRAPH_FILENAME
    # The routine that reads the blocks is staged beside them, in the directory the keyword names.
    assert keywords["FORTRAN_FILE"] == T.USER_FORTRAN_DIR
    assert "RAINDEF=3" in files[f"{T.USER_FORTRAN_DIR}/runoff_scs_cn.f"]
    rows = [line.split() for line in files[T.HYETOGRAPH_FILENAME].splitlines()
            if line and not line.startswith("#") and " " in line]
    assert rows[0] == ["3600.000", "1.50000"]
    assert rows[1] == ["7200.000", "4.00000"]
    assert rows[2] == ["10800.000", "0.25000"]
    # The tail past the last simulated instant is DRY, so a storm that stops
    # inside the run stops in the file too.
    assert rows[-1] == ["21600.000", "0.00000"]


def test_an_ingested_record_is_written_at_its_own_cadence_from_the_run_s_zero():
    """The record states its instants, so a quarter-hourly one is four blocks an
    hour and one that closed before the run opened is not this run's rain."""
    from trid3nt.inputs.rain import rain

    record = rain({"times": ["2020-06-01T00:00", "2020-06-01T00:15",
                             "2020-06-01T00:30", "2020-06-01T00:45"],
                   "precip_mm": [9.0, 1.5, 4.0, 0.25], "units": "mm"},
                  at="2020-06-01T00:15:00Z")
    _keywords, files = _storm(rain=record, until_s=3600.0)
    rows = [line.split() for line in files[T.HYETOGRAPH_FILENAME].splitlines()
            if line and not line.startswith("#") and " " in line]
    assert rows[:3] == [["900.000", "1.50000"], ["1800.000", "4.00000"],
                        ["2700.000", "0.25000"]]


def test_a_block_open_across_the_run_s_zero_gives_the_share_that_falls_after_it():
    """A run opening off the record's stamps starts inside an interval: a third
    of that quarter hour is this run's, so a third of its depth is."""
    from trid3nt.inputs.rain import rain

    record = rain({"times": ["2020-06-01T00:00", "2020-06-01T00:15",
                             "2020-06-01T00:30"],
                   "precip_mm": [9.0, 1.5, 4.0], "units": "mm"},
                  at="2020-06-01T00:10:00Z")
    _keywords, files = _storm(rain=record, until_s=3600.0)
    rows = [line.split() for line in files[T.HYETOGRAPH_FILENAME].splitlines()
            if line and not line.startswith("#") and " " in line]
    assert rows[:3] == [["300.000", "3.00000"], ["1200.000", "1.50000"],
                        ["2100.000", "4.00000"]]


def test_a_measured_record_leaves_the_constant_branch_alone():
    keywords, _files = _storm(rain=Rain.every(3600.0, [1.0, 2.0]), until_s=7200.0)
    assert "RAIN_OR_EVAPORATION_IN_MM_PER_DAY" not in keywords


def test_a_design_storm_without_hours_keeps_the_native_duration():
    keywords, _ = _storm(rain=DesignStorm(288.0))
    assert "DURATION_OF_RAIN_OR_EVAPORATION_IN_HOURS" not in keywords


def test_no_rain_refuses_by_name():
    with pytest.raises(Exception, match="rain"):
        _storm(rain=None)


def test_horton_refuses_measured_rain():
    with pytest.raises(Exception, match="rain.*RAINFALL_RUNOFF_MODEL"):
        T.T2D.COMPOSITES["storm"].apply(
            T.Storm(rain=Rain.every(900, [1, 2])),
            {"settled": {"until_s": 3600}, "RAINFALL_RUNOFF_MODEL": 2})


def test_the_storm_is_a_composite_the_wrapper_expands():
    assert "storm" in T.T2D.COMPOSITES
