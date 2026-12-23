"""SYNTHETIC VERIFICATION ONLY. A four-profile reach, one hydrograph, one rating law and a coarse water line in the engine's own formats."""

import runpy

import pytest

from trid3nt import case, templates
from trid3nt.assist.codegen import _render
from trid3nt.engines.mascaret import authoring
from trid3nt.engines.mascaret.errors import MascaretError
from trid3nt.engines.mascaret.modules.outputs import products
from trid3nt.workspace.model import Form

_NAME = "mascaret_flood_wave"
_GEOMETRY = """PROFIL Bief_1 ORIGINE 0.0
0.0 80.0 T
10.0 64.0 T
800.0 60.0 B
900.0 57.0 B
1000.0 60.0 B
1800.0 70.0 T
PROFIL Bief_1 INT_1 10000.0
0.0 80.0 T
10.0 63.0 T
800.0 59.0 B
900.0 56.0 B
1000.0 59.0 B
1800.0 69.0 T
PROFIL Bief_1 EXTREMITE 20000.0
0.0 80.0 T
10.0 62.0 T
800.0 58.0 B
900.0 55.0 B
1000.0 58.0 B
1800.0 68.0 T
"""
_HYDROGRAPH = "# loi_1\n# Temps (s) Debit\n         S\n 0.0 300.0\n 14400.0 1000.0\n 28800.0 300.0\n"
_RATING = "# loi_2\n# Cote Debit\n 18.5 100.0\n 20.6 300.0\n 22.8 1000.0\n"
_LINE = [[-98.0, 38.0], [-97.7, 38.0]]
_KEYWORDS = dict(MAIN_CHANNEL_COEFFICIENT=35.0, FLOODPLAIN_COEFFICIENT=15.0, PAS_D_ESPACE_DE_LA_SERIE=500.0)


def _water_line(first=0.0, last=20000.0):
    xs = [first, (first + last) / 2, last]
    return ("RESULTATS CALCUL,DATE :  11/10/12 10:09\nFICHIER RESULTAT MASCARET\n IMAX  =  3 NBBIEF=    1\n X\n"
            + " ".join(f"{x:.2f}" for x in xs) + "\n Z\n 60 59 58\n Q\n 300 300 300\n FIN\n")


@pytest.fixture
def files(tmp_path):
    for name, text in (("reach.geo", _GEOMETRY), ("init.lig", _water_line()), ("flood.loi", _HYDROGRAPH), ("rating.loi", _RATING)):
        (tmp_path / name).write_text(text)
    return dict(geometry=str(tmp_path / "reach.geo"), initial_line=str(tmp_path / "init.lig"),
                hydrograph=str(tmp_path / "flood.loi"), reach=_LINE)


def _stage(root, monkeypatch, args):
    model = case(root).model(_NAME)
    script = root / "case.py"
    script.write_text(_render(_NAME, model, args, Form({}, ready=True)).replace("m.run()", "m.run(plan=True)"))
    monkeypatch.chdir(root)
    return runpy.run_path(str(script), run_name="__main__")["result"].form


def test_the_case_script_stages_the_supplied_files_and_a_deck_over_the_engines_defaults(tmp_path, monkeypatch, files):
    root = tmp_path / "case"
    form = _stage(root, monkeypatch, dict(files, rating_curve=str(tmp_path / "rating.loi"), **_KEYWORDS))
    assert form.ready and form.checked, form.refusal
    work = root / "cache" / "mascaret" / form.deck.run_id
    assert (work / "geometrie").read_text() == _GEOMETRY and (work / "hydrogramme.loi").read_text() == _HYDROGRAPH
    deck = (work / "run.xcas").read_text(encoding="latin-1")
    for fragment in ("<tempsMax>28800.0</tempsMax>", "<abscFin>20000.0</abscFin>", "<typeCond>1 4</typeCond>",
                     "<pasEspacePlage>500.0</pasEspacePlage>", "<coefLitMin>35.0</coefLitMin>", "<nbPas>250</nbPas>",
                     "<valeursPas>0.1</valeursPas>", "<pasTempsVar>true</pasTempsVar>", "<pasStock>10</pasStock>",
                     "<code>3</code>", "<nbCourant>1.0</nbCourant>", "<formatFichLig>2</formatFichLig>",
                     "<fichResultat>run.opt</fichResultat>"):
        assert fragment in deck
    assert (work / "tarage.loi").read_text() == _RATING


def test_a_normal_depth_end_writes_one_law(tmp_path, monkeypatch, files):
    form = _stage(tmp_path / "case", monkeypatch, dict(files, normal_depth=True, **_KEYWORDS))
    assert form.checked, form.refusal
    work = tmp_path / "case" / "cache" / "mascaret" / form.deck.run_id
    deck = (work / "run.xcas").read_text(encoding="latin-1")
    assert "<typeCond>1 7</typeCond>" in deck and "<numLoi>1 0</numLoi>" in deck and "<nb>1</nb>" in deck
    assert not (work / "tarage.loi").exists()


def test_what_the_engine_has_no_value_for_refuses_by_name(tmp_path, files):
    form = case(tmp_path / "empty").model(_NAME).run(plan=True).form
    assert not form.ready
    assert all(name in form.refusal[1] for name in ("geometry", "initial_line", "hydrograph", "reach", "rating_curve"))
    form = case(tmp_path / "bare").model(_NAME, normal_depth=True, **files).run(plan=True).form
    assert not form.checked
    for keyword in ("MAIN CHANNEL COEFFICIENT", "FLOODPLAIN COEFFICIENT", "PAS D'ESPACE DE LA SERIE"):
        assert keyword in str(form.refusal)
    form = case(tmp_path / "fixed").model(_NAME, normal_depth=True, ABSCISSE_FIN=1.0, **files, **_KEYWORDS).run(plan=True).form
    assert not form.checked and "ABSCISSE FIN" in str(form.refusal)


def test_files_the_deck_cannot_read_refuse():
    with pytest.raises(MascaretError, match="increasing abscissa"):
        authoring.geometry(_GEOMETRY.replace("INT_1 10000", "INT_1 0"))
    with pytest.raises(MascaretError, match="one reach"):
        authoring.geometry(_GEOMETRY.replace("PROFIL Bief_1 INT_1", "PROFIL Bief_2 INT_1"))
    with pytest.raises(MascaretError, match="hydrograph"):
        authoring.hydrograph("0 1\n0 2\n")
    with pytest.raises(MascaretError, match="rating_curve"):
        authoring.rating("18 100\n17 200\n")
    reach = authoring.geometry(_GEOMETRY)
    assert authoring.initial_line(_water_line(), reach["profiles"]) == 2
    with pytest.raises(MascaretError, match="cover the reach"):
        authoring.initial_line(_water_line(0.0, 5000.0), reach["profiles"])
    with pytest.raises(MascaretError, match="initial_line"):
        authoring.initial_line("not a water line", reach["profiles"])
    with pytest.raises(MascaretError, match="metres along the line"):
        authoring.place({"type": "LineString", "coordinates": [[-98, 38], [-97.99, 38]]}, reach)
    at = authoring.place({"type": "LineString", "coordinates": _LINE}, reach)
    first, last = at([0.0, 20000.0])
    assert first == pytest.approx(_LINE[0]) and last[0] > first[0]


_OPT = '[variables]\n"Cote du fond";"ZREF";"m";4\n"Cote de l eau";"Z";"m";3\n"Debit total";"Q";"m3/s";3\n"Hauteur";"Y";"m";3\n[resultats]\n' + "".join(
    f'  {t:.1f};" 1";"{i}";{x:.2f};{z:.4f};{z + y:.3f};{q:.3f};{y:.3f}\n'
    for t, q, y in ((0.0, 300.0, 3.0), (3600.0, 900.0, 5.0), (7200.0, 500.0, 4.0))
    for i, (x, z) in ((1, (0.0, 57.0)), (2, (500.0, 56.5)), (3, (1000.0, 56.0))))


def test_the_peaks_the_profile_and_the_hydrographs_are_read_off_the_result(tmp_path):
    reach = authoring.geometry(_GEOMETRY)
    at = authoring.place({"type": "LineString", "coordinates": _LINE}, reach)
    items = products(_OPT, at, templates.document(_NAME).outputs.captions)
    peaks = items[0].product.features["features"]
    assert len(peaks) == 3 and len(items) == 4
    assert peaks[0]["properties"]["peak_discharge_m3s"] == 900.0 and peaks[0]["properties"]["peak_discharge_at_s"] == 3600.0
    assert peaks[2]["properties"]["peak_water_level_m"] == pytest.approx(61.0)
    profile = items[1].product.payload["vega_lite_spec"]["data"]["values"]
    assert len(profile) == 6
    assert [row["peak_discharge_m3s"] for row in items[2].product.payload["vega_lite_spec"]["data"]["values"]] == [900.0] * 3
    assert len(items[3].product.payload["vega_lite_spec"]["data"]["values"]) == 9
    with pytest.raises(MascaretError, match=".opt"):
        authoring.results("")


def test_a_native_deck_is_staged_as_written(tmp_path, files):
    steering = tmp_path / "deck.xcas"
    steering.write_text("<fichierCas><fichMotsCles>deck.xcas</fichMotsCles><fichResultat>deck.opt</fichResultat><fichier>geometrie</fichier><typeCond>1 7</typeCond></fichierCas>")
    form = case(tmp_path / "case").model("mascaret", steering=str(steering), files={"geometrie": files["geometry"]}).run(plan=True).form
    assert form.checked, form.refusal
    work = tmp_path / "case" / "cache" / "mascaret" / form.deck.run_id
    assert (work / "deck.xcas").read_text() == steering.read_text() and (work / "geometrie").read_text() == _GEOMETRY
    assert not case(tmp_path / "bare").model("mascaret").run(plan=True).form.ready
