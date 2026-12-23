"""Write the .xcas of a supplied 1D reach from the engine's dictionary, and read the engine's own files back."""

from __future__ import annotations

import json
import math
import re
from functools import cache
from pathlib import Path
from xml.sax.saxutils import escape

from .errors import MascaretError
from .modules import MASCARET

GEOMETRY = "geometrie"
INITIAL_LINE = "init.lig"
UPSTREAM_LAW = "hydrogramme.loi"
DOWNSTREAM_LAW = "tarage.loi"
STEERING = "run.xcas"
RESULT = "run.opt"
LISTING = "run.lis"
RESTART = "run_ecr.rep"
#: The engine's own downstream conditions (TYPE DE CONDITION): a law by discharge, and the normal depth of the last section.
_RATING, _NORMAL_DEPTH = 4, 7

#: Every element of a one-reach hydraulic deck, in the order the engine's own examples write them. A path is the
#: dictionary's PATHNODE; a path with no row is structure the deck states itself.
_DECK = (
    "parametresGeneraux/versionCode", "parametresGeneraux/code", "parametresGeneraux/fichMotsCles",
    "parametresGeneraux/dictionaire", "parametresGeneraux/progPrincipal", "parametresGeneraux/sauveModele",
    "parametresGeneraux/fichSauvModele", "parametresGeneraux/validationCode", "parametresGeneraux/typeValidation",
    "parametresGeneraux/presenceCasiers", "parametresGeneraux/bibliotheques/bibliotheque",
    "parametresModelePhysique/perteChargeConf", "parametresModelePhysique/compositionLits",
    "parametresModelePhysique/conservFrotVertical", "parametresModelePhysique/elevCoteArrivFront",
    "parametresModelePhysique/interpolLinStrickler", "parametresModelePhysique/debordement/litMajeur",
    "parametresModelePhysique/debordement/zoneStock",
    "parametresNumeriques/calcOndeSubmersion", "parametresNumeriques/decentrement",
    "parametresNumeriques/froudeLimCondLim", "parametresNumeriques/traitImplicitFrot",
    "parametresNumeriques/hauteurEauMini", "parametresNumeriques/implicitNoyauTrans",
    "parametresNumeriques/optimisNoyauTrans", "parametresNumeriques/perteChargeAutoElargissement",
    "parametresNumeriques/termesNonHydrostatiques", "parametresNumeriques/apportDebit",
    "parametresNumeriques/attenuationConvection",
    "parametresTemporels/pasTemps", "parametresTemporels/tempsInit", "parametresTemporels/critereArret",
    "parametresTemporels/nbPasTemps", "parametresTemporels/tempsMax", "parametresTemporels/pasTempsVar",
    "parametresTemporels/nbCourant", "parametresTemporels/coteMax", "parametresTemporels/abscisseControle",
    "parametresTemporels/biefControle",
    "parametresGeometrieReseau/geometrie/fichier", "parametresGeometrieReseau/geometrie/format",
    "parametresGeometrieReseau/geometrie/profilsAbscAbsolu",
    "parametresGeometrieReseau/listeBranches/nb", "parametresGeometrieReseau/listeBranches/numeros",
    "parametresGeometrieReseau/listeBranches/abscDebut", "parametresGeometrieReseau/listeBranches/abscFin",
    "parametresGeometrieReseau/listeBranches/numExtremDebut", "parametresGeometrieReseau/listeBranches/numExtremFin",
    "parametresGeometrieReseau/listeNoeuds/nb", "parametresGeometrieReseau/listeNoeuds/noeuds",
    "parametresGeometrieReseau/extrLibres/nb", "parametresGeometrieReseau/extrLibres/num",
    "parametresGeometrieReseau/extrLibres/numExtrem", "parametresGeometrieReseau/extrLibres/noms",
    "parametresGeometrieReseau/extrLibres/typeCond", "parametresGeometrieReseau/extrLibres/numLoi",
    "parametresConfluents/nbConfluents", "parametresConfluents/confluents",
    "parametresPlanimetrageMaillage/methodeMaillage", "parametresPlanimetrageMaillage/planim/nbPas",
    "parametresPlanimetrageMaillage/planim/nbZones", "parametresPlanimetrageMaillage/planim/valeursPas",
    "parametresPlanimetrageMaillage/planim/num1erProf", "parametresPlanimetrageMaillage/planim/numDerProf",
    "parametresPlanimetrageMaillage/maillage/modeSaisie", "parametresPlanimetrageMaillage/maillage/sauvMaillage",
    "parametresPlanimetrageMaillage/maillage/maillageClavier/nbSections",
    "parametresPlanimetrageMaillage/maillage/maillageClavier/nbPlages",
    "parametresPlanimetrageMaillage/maillage/maillageClavier/num1erProfPlage",
    "parametresPlanimetrageMaillage/maillage/maillageClavier/numDerProfPlage",
    "parametresPlanimetrageMaillage/maillage/maillageClavier/pasEspacePlage",
    "parametresPlanimetrageMaillage/maillage/maillageClavier/nbZones",
    "parametresSingularite/nbSeuils", "parametresApportDeversoirs",
    "parametresCalage/frottement/loi", "parametresCalage/frottement/nbZone", "parametresCalage/frottement/numBranche",
    "parametresCalage/frottement/absDebZone", "parametresCalage/frottement/absFinZone",
    "parametresCalage/frottement/coefLitMin", "parametresCalage/frottement/coefLitMaj",
    "parametresCalage/zoneStockage/nbProfils",
    "parametresLoisHydrauliques/nb", "parametresLoisHydrauliques/lois",
    "parametresConditionsInitiales/repriseEtude/repriseCalcul", "parametresConditionsInitiales/ligneEau/LigEauInit",
    "parametresConditionsInitiales/ligneEau/modeEntree", "parametresConditionsInitiales/ligneEau/fichLigEau",
    "parametresConditionsInitiales/ligneEau/formatFichLig", "parametresConditionsInitiales/ligneEau/nbPts",
    "parametresImpressionResultats/titreCalcul", "parametresImpressionResultats/impression/impressionGeometrie",
    "parametresImpressionResultats/impression/impressionPlanimetrage",
    "parametresImpressionResultats/impression/impressionReseau",
    "parametresImpressionResultats/impression/impressionLoiHydraulique",
    "parametresImpressionResultats/impression/impressionligneEauInitiale",
    "parametresImpressionResultats/impression/impressionCalcul",
    "parametresImpressionResultats/pasStockage/premPasTpsStock", "parametresImpressionResultats/pasStockage/pasStock",
    "parametresImpressionResultats/pasStockage/pasImpression",
    "parametresImpressionResultats/resultats/fichResultat", "parametresImpressionResultats/resultats/postProcesseur",
    "parametresImpressionResultats/listing/fichListing", "parametresImpressionResultats/fichReprise/fichRepriseEcr",
    "parametresImpressionResultats/rubens/ecartInterBranch", "parametresImpressionResultats/stockage/option",
    "parametresImpressionResultats/stockage/nbSite",
    "parametresVariablesCalculees/variablesCalculees", "parametresVariablesStockees/variablesStockees",
)

#: The elements the files fix; stating the keyword of one refuses, because the deck would contradict its own files.
_FIXED = frozenset({
    "parametresGeneraux/fichMotsCles", "parametresGeometrieReseau/geometrie/fichier",
    "parametresGeometrieReseau/listeBranches/numeros", "parametresGeometrieReseau/listeBranches/abscDebut",
    "parametresGeometrieReseau/listeBranches/abscFin", "parametresGeometrieReseau/extrLibres/typeCond",
    "parametresGeometrieReseau/listeBranches/numExtremDebut", "parametresGeometrieReseau/listeBranches/numExtremFin",
    "parametresGeometrieReseau/extrLibres/numLoi", "parametresConditionsInitiales/ligneEau/fichLigEau",
    "parametresConditionsInitiales/ligneEau/LigEauInit", "parametresConditionsInitiales/ligneEau/formatFichLig",
    "parametresImpressionResultats/resultats/fichResultat",
    "parametresImpressionResultats/resultats/postProcesseur", "parametresImpressionResultats/listing/fichListing",
    "parametresImpressionResultats/fichReprise/fichRepriseEcr",
    "parametresPlanimetrageMaillage/planim/valeursPas", "parametresPlanimetrageMaillage/planim/num1erProf",
    "parametresPlanimetrageMaillage/planim/numDerProf",
    "parametresPlanimetrageMaillage/maillage/maillageClavier/num1erProfPlage",
    "parametresPlanimetrageMaillage/maillage/maillageClavier/numDerProfPlage",
    "parametresPlanimetrageMaillage/maillage/maillageClavier/nbSections",
    "parametresPlanimetrageMaillage/maillage/maillageClavier/nbZones", "parametresPlanimetrageMaillage/methodeMaillage",
    "parametresCalage/frottement/absDebZone", "parametresCalage/frottement/absFinZone",
    "parametresCalage/frottement/numBranche", "parametresLoisHydrauliques/nb",
})


@cache
def _by_path():
    """Each element's dictionary row by its PATHNODE; the dictionary file is the only holder of the path."""
    rows = json.loads((MASCARET.dictionary_dir() / "mascaret.json").read_text())["keywords"]
    # MODULE_INPUT keeps the dictionary's order, so the rows pair with their slots one to one.
    return {re.sub(r"\s+", "", row["pathnode"]).removeprefix("parametresCas/"): slot for row, slot in zip(rows, MASCARET.MODULE_INPUT.values(), strict=True)}


def _node(slot):
    return next(path for path, row in _by_path().items() if row is slot)


def _text(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return " ".join(_text(item) for item in value)
    if isinstance(value, float):
        return repr(value)
    return escape(str(value).strip())


def numbers(text):
    """The numbers of a native table's rows, skipping its comment lines and its one-letter mode line."""
    rows = []
    for line in text.splitlines():
        words = line.split()
        if not words or words[0].startswith("#") or (len(words) == 1 and words[0].isalpha()):
            continue
        try:
            rows.append([float(w) for w in words])
        except ValueError as exc:
            raise MascaretError(f"A law row must be numbers: {line.strip()!r}.", error_code="MASCARET_LAW_INVALID") from exc
    return rows


def geometry(text):
    """The reach of a .geo: its profiles with their abscissa, and the vertical extent every profile spans."""
    profiles, reaches, heights = [], set(), []
    for line in text.splitlines():
        words = line.split()
        if not words:
            continue
        if words[0].upper() == "PROFIL":
            try:
                reaches.add(words[1])
                profiles.append((words[2], float(words[3])))
            except (IndexError, ValueError) as exc:
                raise MascaretError(f"A PROFIL line states the reach, the profile and its abscissa: {line.strip()!r}.",
                                    error_code="MASCARET_GEOMETRY_INVALID") from exc
        elif profiles and len(words) >= 2:
            try:
                heights.append(float(words[1]))
            except ValueError as exc:
                raise MascaretError(f"A profile point states its distance and its elevation: {line.strip()!r}.",
                                    error_code="MASCARET_GEOMETRY_INVALID") from exc
    if len(reaches) != 1 or len(profiles) < 2 or not heights:
        raise MascaretError("Supply a .geo of one reach with at least two profiles; a network of reaches is not this "
                            "template's.", error_code="MASCARET_GEOMETRY_INVALID")
    positions = [position for _, position in profiles]
    if any(b <= a for a, b in zip(positions, positions[1:])) or not all(map(math.isfinite, positions + heights)):
        raise MascaretError("Order the profiles by increasing abscissa, each once.", error_code="MASCARET_GEOMETRY_INVALID")
    return {"profiles": profiles, "top": max(heights), "bottom": min(heights)}


def hydrograph(text):
    """An upstream law as (seconds, discharge) rows: times increase, discharge is finite and not negative."""
    rows = numbers(text)
    if len(rows) < 2 or any(len(row) != 2 for row in rows) or any(b[0] <= a[0] for a, b in zip(rows, rows[1:])) \
            or any(q < 0 or not math.isfinite(q) for _, q in rows):
        raise MascaretError("State hydrograph rows as time in seconds and discharge in m3/s, times increasing.",
                            error_code="MASCARET_LAW_INVALID")
    return rows


def rating(text):
    """A downstream rating curve as (elevation, discharge) rows, both increasing."""
    rows = numbers(text)
    if len(rows) < 2 or any(len(row) != 2 for row in rows) or any(b[0] <= a[0] or b[1] <= a[1] for a, b in zip(rows, rows[1:])):
        raise MascaretError("State rating_curve rows as elevation in m and discharge in m3/s, each increasing.",
                            error_code="MASCARET_LAW_INVALID")
    return rows


def initial_line(text, profiles):
    """The initial water line's engine format (1 OPTHYCA, 2 LIDO) and its abscissas, which must cover the reach it starts."""
    try:
        if text.lstrip().startswith("[variables]"):
            kind, xs = 1, sorted({row[2] for row in results(text)[1] if row[0] == results(text)[1][0][0]})
        else:
            words = text.split()
            start = words.index("X") + 1
            kind, xs = 2, [float(w) for w in words[start:min(i for i, w in enumerate(words) if w in ("Z", "Q", "FIN") and i > start)]]
    except (ValueError, IndexError, MascaretError) as exc:
        raise MascaretError("Supply initial_line as the engine's own water line: a LIDO .lig (X, Z and Q blocks) or an "
                            "OPTHYCA .opt.", error_code="MASCARET_INITIAL_LINE_INVALID") from exc
    first, last = profiles[0][1], profiles[-1][1]
    if not xs or min(xs) > first or max(xs) < last:
        raise MascaretError(f"initial_line spans {min(xs, default=0):g} to {max(xs, default=0):g} m and the profiles "
                            f"{first:g} to {last:g} m; the line must cover the reach.", error_code="MASCARET_INITIAL_LINE_SHORT")
    return kind


def xcas(reach, upstream, downstream, line, stated):
    """The deck text for a reach: dictionary defaults, what the files fix, then the keywords stated by their names."""
    paths = _by_path()
    profiles = reach["profiles"]
    first, last = profiles[0][1], profiles[-1][1]
    fixed = {
        "parametresGeneraux/fichMotsCles": STEERING,
        "parametresGeometrieReseau/geometrie/fichier": GEOMETRY,
        "parametresGeometrieReseau/listeBranches/numeros": 1,
        "parametresGeometrieReseau/listeBranches/abscDebut": float(first),
        "parametresGeometrieReseau/listeBranches/abscFin": float(last),
        "parametresGeometrieReseau/listeBranches/numExtremDebut": 1,
        "parametresGeometrieReseau/listeBranches/numExtremFin": 2,
        "parametresPlanimetrageMaillage/planim/num1erProf": 1,
        "parametresPlanimetrageMaillage/planim/numDerProf": len(profiles),
        "parametresPlanimetrageMaillage/maillage/maillageClavier/num1erProfPlage": 1,
        "parametresPlanimetrageMaillage/maillage/maillageClavier/numDerProfPlage": len(profiles),
        "parametresPlanimetrageMaillage/methodeMaillage": 5,
        "parametresPlanimetrageMaillage/maillage/maillageClavier/nbSections": 0,
        "parametresPlanimetrageMaillage/maillage/maillageClavier/nbZones": 0,
        "parametresCalage/frottement/numBranche": 1,
        "parametresCalage/frottement/absDebZone": float(first),
        "parametresCalage/frottement/absFinZone": float(last),
        "parametresConditionsInitiales/ligneEau/LigEauInit": True,
        "parametresConditionsInitiales/ligneEau/fichLigEau": INITIAL_LINE,
        "parametresConditionsInitiales/ligneEau/formatFichLig": line,
        "parametresImpressionResultats/resultats/fichResultat": RESULT,
        "parametresImpressionResultats/resultats/postProcesseur": 2,
        "parametresImpressionResultats/listing/fichListing": LISTING,
        "parametresImpressionResultats/fichReprise/fichRepriseEcr": RESTART,
        "parametresGeometrieReseau/extrLibres/typeCond": [1, _RATING if downstream else _NORMAL_DEPTH],
        "parametresGeometrieReseau/extrLibres/numLoi": [1, 2] if downstream else [1, 0],
        "parametresLoisHydrauliques/nb": 2 if downstream else 1,
        # The tables cover the reach's whole vertical extent, in the step count the deck states.
        "parametresPlanimetrageMaillage/planim/valeursPas": None,
        # The run ends where the upstream law does.
        "parametresTemporels/tempsMax": float(upstream[-1][0]),
    }
    by_name = {}
    for name, value in stated.items():
        slot = MASCARET.slot(MASCARET.identify(name))
        by_name[_node(slot)] = (slot, value)
    for path in by_name.keys() & (_FIXED - {"parametresPlanimetrageMaillage/planim/valeursPas"}):
        raise MascaretError(f"{by_name[path][0].keyword} is written from the supplied files; state it by changing them.",
                            error_code="MASCARET_KEYWORD_FIXED")
    steps = by_name.get("parametresPlanimetrageMaillage/planim/nbPas", (None, None))[1]
    nb_steps = steps if steps is not None else paths["parametresPlanimetrageMaillage/planim/nbPas"].engine_default
    fixed["parametresPlanimetrageMaillage/planim/valeursPas"] = math.ceil(
        (reach["top"] - reach["bottom"]) / nb_steps * 1000) / 1000
    values, open_slots = {}, []
    for path in _DECK:
        slot = paths.get(path)
        if path in by_name:
            values[path] = by_name[path][1]
        elif path in fixed:
            values[path] = fixed[path]
        elif slot is not None and not slot.is_open:
            values[path] = slot.engine_default
        elif slot is not None and path not in _STRUCTURE:
            open_slots.append(slot.keyword)
    if open_slots:
        raise MascaretError(f"State {', '.join(open_slots)}: the engine has no default and the supplied files do not fix "
                            f"{'it' if len(open_slots) == 1 else 'them'}.", error_code="MASCARET_KEYWORD_UNSTATED")
    lines = ['<?xml version="1.0" encoding="ISO-8859-1"?>', '<!DOCTYPE fichierCas SYSTEM "mascaret-1.0.dtd">',
             "<fichierCas>", "  <parametresCas>"]
    open_path: list[str] = []
    for path in _DECK:
        if path not in values and path not in _STRUCTURE:
            continue
        parts = path.split("/")
        shared = 0
        while shared < len(open_path) and shared < len(parts) - 1 and open_path[shared] == parts[shared]:
            shared += 1
        for tag in reversed(open_path[shared:]):
            lines.append(f"{'  ' * (len(open_path) + 1)}</{tag}>")
            open_path.pop()
        for tag in parts[shared:-1]:
            lines.append(f"{'  ' * (len(open_path) + 2)}<{tag}>")
            open_path.append(tag)
        pad = "  " * (len(open_path) + 2)
        lines.extend(_STRUCTURE[path](pad, values, upstream, downstream) if path in _STRUCTURE
                     else [f"{pad}<{parts[-1]}>{_text(values[path])}</{parts[-1]}>"])
    for tag in reversed(open_path):
        lines.append(f"{'  ' * (len(open_path) + 1)}</{tag}>")
        open_path.pop()
    lines += ["  </parametresCas>", "</fichierCas>", ""]
    return "\n".join(lines)


def _empty(tag):
    return lambda pad, *_: [f"{pad}<{tag}/>"]


def _names(pad, values, upstream, downstream):
    return [f"{pad}<noms>", f"{pad}  <string>amont</string>", f"{pad}  <string>aval</string>", f"{pad}</noms>"]


def _laws(pad, values, upstream, downstream):
    rows = [("loi_amont", 1, UPSTREAM_LAW)] + ([("loi_aval", 5, DOWNSTREAM_LAW)] if downstream else [])
    out = [f"{pad}<lois>"]
    for name, kind, file in rows:
        out += [f"{pad}  <structureParametresLoi>", f"{pad}    <nom>{name}</nom>", f"{pad}    <type>{kind}</type>",
                f"{pad}    <donnees>", f"{pad}      <modeEntree>1</modeEntree>", f"{pad}      <fichier>{file}</fichier>",
                f"{pad}      <uniteTps>0</uniteTps>", f"{pad}      <nbPoints>0</nbPoints>",
                f"{pad}      <nbDebitsDifferents>0</nbDebitsDifferents>", f"{pad}    </donnees>",
                f"{pad}  </structureParametresLoi>"]
    return [*out, f"{pad}</lois>"]


def _list(pad, values, upstream, downstream, tag="num", items=(1, 2)):
    return [f"{pad}<{tag}>{_text(list(items))}</{tag}>"]


_STRUCTURE = {
    "parametresGeometrieReseau/listeNoeuds/noeuds": _empty("noeuds"),
    "parametresGeometrieReseau/extrLibres/num": lambda *a: _list(*a),
    "parametresGeometrieReseau/extrLibres/numExtrem": lambda *a: _list(*a, tag="numExtrem"),
    "parametresGeometrieReseau/extrLibres/noms": _names,
    "parametresConfluents/confluents": _empty("confluents"),
    "parametresApportDeversoirs": lambda pad, *_: [f"{pad}<parametresApportDeversoirs/>"],
    "parametresLoisHydrauliques/lois": _laws,
}


def check_staged_run(rundir: Path, *, steering, **_):
    """The staged deck names every file it reads, and states the number of laws its extremities use."""
    text = (rundir / steering).read_text(encoding="latin-1")
    for tag in ("fichier", "fichLigEau"):
        for name in re.findall(rf"<{tag}>([^<]+)</{tag}>", text):
            if name.strip() and not (rundir / name.strip()).is_file():
                raise MascaretError(f"The deck reads {name.strip()}, which is not staged.", error_code="MASCARET_FILE_MISSING")
    if "<typeCond>" not in text:
        raise MascaretError("The deck states no boundary condition.", error_code="MASCARET_BOUNDARY_MISSING")


def results(text):
    """The engine's .opt as (variable names, rows): each row is (time, section number, abscissa, *values)."""
    names, rows, section = [], [], ""
    for line in text.splitlines():
        if line.startswith("["):
            section = line.strip()
        elif section == "[variables]" and line.strip():
            names.append(line.split(";")[1].strip('"'))
        elif section == "[resultats]" and line.strip():
            cells = [c.strip().strip('"').strip() for c in line.split(";")]
            rows.append((float(cells[0]), int(cells[2]), float(cells[3]), *[float(c) for c in cells[4:]]))
    if not names or not rows:
        raise MascaretError("Require a MASCARET .opt with variables and results.", error_code="MASCARET_RESULT_UNREAD")
    return names, rows


def place(line, reach):
    """Longitude and latitude of any abscissa of the reach, along the centreline (a list of lon/lat pairs or a GeoJSON LineString) whose first vertex is its first profile."""
    import numpy as np
    from pyproj import Transformer

    from trid3nt.inputs.geometry import utm_epsg_for

    try:
        coordinates = np.asarray(line["coordinates"] if isinstance(line, dict) else line, float)[:, :2]
        if coordinates.ndim != 2 or len(coordinates) < 2 or not np.isfinite(coordinates).all():
            raise ValueError
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise MascaretError("State reach as longitude, latitude pairs from the first profile downstream.",
                            error_code="MASCARET_REACH_INVALID") from exc
    epsg = utm_epsg_for(*coordinates.mean(axis=0))
    forward = Transformer.from_crs(4326, epsg, always_xy=True)
    back = Transformer.from_crs(epsg, 4326, always_xy=True)
    x, y = forward.transform(coordinates[:, 0], coordinates[:, 1])
    along = np.concatenate([[0.0], np.cumsum(np.hypot(np.diff(x), np.diff(y)))])
    first, last = reach["profiles"][0][1], reach["profiles"][-1][1]
    if along[-1] < last - first:
        raise MascaretError(f"reach is {along[-1]:.0f} m long and the profiles span {last - first:.0f} m; the abscissas are metres "
                            "along the line.", error_code="MASCARET_REACH_SHORT")

    def at(abscissas):
        s = np.clip(np.asarray(abscissas, float) - first, 0.0, along[-1])
        lon, lat = back.transform(np.interp(s, along, x), np.interp(s, along, y))
        return [[float(a), float(b)] for a, b in zip(lon, lat)]

    return at
