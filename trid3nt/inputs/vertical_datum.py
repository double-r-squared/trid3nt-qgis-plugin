"""The ZERO two sources count from, or the OFFSET that brings one onto the other.

An unstated zero refuses by name. Two DIFFERING zeros are bridged only by an offset
somebody measured, named as the row it came from: a shift nobody measured would read
as a measurement to every reader downstream.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

__all__ = ["Alignment", "DatumError", "Offset", "align", "measured_offset",
           "record_datum",
           "datum_of", "names_frame", "offset_ask", "offset_row", "one_datum",
           "one_frame", "onto_frame", "published_offset", "served_frames"]

class DatumError(RuntimeError):
    """A typed refusal: ``DATUM_UNSTATED`` or ``DATUMS_DIFFER``."""

    error_code: str
    retryable: bool = False

    def __init__(self, error_code: str, message: str) -> None:
        super().__init__(message)
        self.error_code = error_code


#: The surface a DEPTH hangs below, by the word its source states the datum in. A Great Lakes survey writes IGLD85 on every
#: point and its plot sheet says its soundings are referenced to the Low Water Datum on that system - the surface VDatum
#: serves as LWD_IGLD85, metres from the system's own zero. A word not listed here is the zero its source states.
_DEPTH_ZERO = {"igld85": "LWD_IGLD85"}


def datum_of(source: Any) -> str:
    """What ONE source states its elevations (or the surface its depths hang below) are counted from, or "".

    A bare source NAME is looked up on the row that declares it."""
    stated = (source.get("vertical_datum") if isinstance(source, Mapping)
              else getattr(source, "vertical_datum", None))
    if stated:
        quantity = (source.get("quantity") if isinstance(source, Mapping) else getattr(source, "quantity", None))
        word = str(stated).strip()
        if str(quantity or "").startswith("depth"):
            return _DEPTH_ZERO.get(re.sub(r"[^a-z0-9]", "", word.lower()), word)
        return word
    return _stated(source) if isinstance(source, str) else ""


def record_datum(source: Any) -> str:
    """The zero a fetched RECORD is counted from, or "".

    Per-feature zeros are the record's only where every feature that names one names
    the SAME one: two zeros is two records and no single shift reads them."""
    stated = datum_of(source)
    if stated or source is None:
        return stated
    from .geometry import artifact_class

    # A zero carried per FEATURE is a vector record's fact. A surface has no
    # features, and reading one for them is a vector reader over a raster.
    if artifact_class(source) == "raster":
        return ""
    from .geometry import GeometryReadError, read_geometry_doc

    try:
        doc = read_geometry_doc(source)
    except (GeometryReadError, OSError, ValueError):
        return ""
    features = (doc.get("features") or ()) if isinstance(doc, Mapping) else ()
    named = {str((f.get("properties") or {}).get("vertical_datum") or "").strip()
             for f in features if isinstance(f, Mapping)}
    named.discard("")
    return named.pop() if len(named) == 1 else ""


def one_datum(*sources: Any, code_prefix: str = "") -> str:
    """The vertical datum EVERY source states, or a typed refusal.

    ``code_prefix`` stamps the caller's own error family onto the refusal."""
    for source in sources:
        contradicted(source)
    stated = {_label(source): datum_of(source) for source in sources}
    missing = sorted(name for name, datum in stated.items() if not datum)
    if missing:
        raise DatumError(
            f"{code_prefix}DATUM_UNSTATED",
            f"{', '.join(missing)} states no vertical datum, so a water level "
            "and a bed elevation cannot be placed on one axis. State the datum "
            "on the row from the dataset's own documentation.")
    distinct = sorted(set(stated.values()))
    common = one_frame(distinct)
    if common is None:
        spelled = "; ".join(f"{name} reads on {datum!r}"
                            for name, datum in sorted(stated.items()))
        raise DatumError(
            f"{code_prefix}DATUMS_DIFFER",
            f"{spelled}, and no offset between them is stated anywhere, so one "
            "cannot be placed over the other. Name sources on one datum, or "
            "state the offset on the rows.")
    return common


def one_frame(datums: Sequence[str]) -> str | None:
    """The frame every one of these spellings NAMES, or ``None`` for two frames.

    "NAVD88 (metres, positive up)" and "NAVD88" are one zero; the fullest spelling comes back."""
    stated = [d for d in datums if d]
    if not stated:
        return None
    for candidate in sorted(stated, key=len):
        if all(names_frame(other, candidate) for other in stated):
            return max(stated, key=len)
    return None


def _stated(name: str) -> str:
    from trid3nt.sources._router.registration import get_spec

    return (getattr(get_spec(name), "vertical_datum", None) or "").strip()


def _label(source: Any) -> str:
    """How a refusal NAMES this source: the tool name, or what the layer calls itself."""
    if isinstance(source, str):
        return source
    for field in ("name", "layer_id"):
        found = (source.get(field) if isinstance(source, Mapping)
                 else getattr(source, field, None))
        if found:
            return str(found)
    return repr(source)


@dataclass(frozen=True, slots=True)
class Offset:
    """How far one vertical frame's zero sits above another's, and who measured it.

    ``metres`` is ADDED to an elevation on ``from_frame`` to read it on ``to_frame``; the
    frames are empty on a bare stated shift. ``at`` is where it was measured."""

    metres: float
    from_frame: str = ""
    to_frame: str = ""
    source: str = ""
    uncertainty_m: float | None = None
    at: tuple[float, float] | None = None

    @property
    def names_frames(self) -> bool:
        return bool(self.from_frame and self.to_frame)

    def reversed(self) -> "Offset":
        """The same measurement read the other way, by negation.

        A service conversion through the ellipsoid is not exactly reversible; ask it in the wanted direction."""
        return Offset(metres=-self.metres, from_frame=self.to_frame,
                      to_frame=self.from_frame, source=self.source,
                      uncertainty_m=self.uncertainty_m, at=self.at)

    @property
    def note(self) -> str:
        """What a run SAYS about the shift it applied."""
        bridge = (f" between {self.from_frame} and {self.to_frame}"
                  if self.names_frames else "")
        who = f", stated by {self.source}" if self.source else ", stated on the call"
        how_close = (f" (+/- {self.uncertainty_m:.3f} m)"
                     if self.uncertainty_m is not None else "")
        where = (f" at ({self.at[0]:.5f}, {self.at[1]:.5f})"
                 if self.at is not None else "")
        return f"{self.metres:+.3f} m{bridge}{how_close}{where}{who}"


@dataclass(frozen=True, slots=True)
class Alignment:
    """What it takes to read one source on another's datum: the datum both end up
    on, the metres added to the first, and the PHRASE a caller says it in - which
    is empty where nothing was shifted."""

    datum: str
    shift_m: float
    note: str


def offset_row(value: Any) -> Offset | None:
    """THE ingestion: a fetched offset record, an :class:`Offset`, or a bare number.

    ``None`` only when nothing came. A number is metres the caller stated with no
    frames on it, which is a shift the datums cannot be checked against."""
    if value is None or isinstance(value, Offset):
        return value
    if isinstance(value, bool):
        raise DatumError("DATUM_OFFSET_INVALID",
                         "an offset was given as a boolean, which is not metres.")
    if isinstance(value, (int, float)):
        return Offset(metres=float(value))
    read = (value if isinstance(value, Mapping)
            else {field: getattr(value, field, None)
                  for field in ("offset_m", "from_frame", "to_frame", "source",
                                "uncertainty_m", "lon", "lat")})
    try:
        metres = float(read["offset_m"])
    except (KeyError, TypeError, ValueError):
        raise DatumError(
            "DATUM_OFFSET_INVALID",
            f"{value!r} is not an offset: an offset is metres, or the record a "
            "vertical-datum fetch returns, which states offset_m and the two "
            "frames it bridges.")
    uncertainty = read.get("uncertainty_m")
    lon, lat = read.get("lon"), read.get("lat")
    return Offset(metres=metres,
                  from_frame=str(read.get("from_frame") or "").strip(),
                  to_frame=str(read.get("to_frame") or "").strip(),
                  source=str(read.get("source") or "").strip(),
                  uncertainty_m=(float(uncertainty) if uncertainty is not None
                                 else None),
                  at=((float(lon), float(lat)) if lon is not None
                      and lat is not None else None))


def names_frame(datum: str, frame: str) -> bool:
    """Does this stated datum NAME that frame?

    A source states its datum in its own words - "NAVD88 (metres, positive up)",
    "SD (Columbia River Datum: CRD)" - so the frame is looked for as a run of its
    words. A frame whose name ENDS another's (IGLD85 in LWD_IGLD85) reads as present
    in the longer one."""
    words = re.findall(r"[a-z0-9]+", str(datum or "").lower())
    wanted = re.findall(r"[a-z0-9]+", str(frame or "").lower())
    if not wanted:
        return False
    return any(words[i:i + len(wanted)] == wanted
               for i in range(len(words) - len(wanted) + 1))


def align(source: Any, onto: Any, *, offset: Any = None,
          code_prefix: str = "") -> Alignment:
    """Read ``source``'s elevations on ``onto``'s datum, or refuse by name.

    Same datum shifts nothing; different datums need the ``offset`` row, checked against
    both frames, and an absent one refuses."""
    here, there = datum_of(source), datum_of(onto)
    if one_frame([here, there]) or not (here and there):
        return Alignment(datum=one_datum(source, onto, code_prefix=code_prefix),
                         shift_m=0.0, note="")
    bridge = offset_row(offset)
    if bridge is None:
        one_datum(source, onto, code_prefix=code_prefix)
    if bridge.names_frames:
        if names_frame(there, bridge.from_frame) and names_frame(here, bridge.to_frame):
            bridge = bridge.reversed()
        elif not (names_frame(here, bridge.from_frame)
                  and names_frame(there, bridge.to_frame)):
            raise DatumError(
                f"{code_prefix}DATUM_OFFSET_MISMATCH",
                f"the offset bridges {bridge.from_frame} and {bridge.to_frame}, "
                f"and what it was applied to reads on {here!r} and {there!r}. An "
                "offset between two other frames is not a conversion between "
                "these; name the offset the two sources actually need.")
    return Alignment(datum=there, shift_m=bridge.metres,
                     note=f"read on {there} through a stated offset of {bridge.note}")


#: The national frames a district's metadata names its project datum against, by the words the published sentence spells them in.
_FRAME_WORDS: tuple[tuple[str, str], ...] = (
    ("north american vertical datum of 1988", "NAVD88"),
    ("navd 88", "NAVD88"),
    ("navd88", "NAVD88"),
    ("national geodetic vertical datum of 1929", "NGVD29"),
    ("ngvd 29", "NGVD29"),
    ("ngvd29", "NGVD29"),
    ("mean lower low water", "MLLW"),
    ("mllw", "MLLW"),
    ("international great lakes datum", "IGLD85"),
    ("igld 85", "IGLD85"),
)

#: The sentence a district states its project datum's shift in, in a package's metadata and nowhere machine-readable:
#: "CRD is 5.28 feet above the North American Vertical Datum of 1988". "Below" is the same measurement read the other way.
_OFFSET_SENTENCE = re.compile(
    r"(?P<datum>[A-Za-z0-9 ]{2,40}?)\s+is\s+(?P<value>[0-9]+(?:\.[0-9]+)?)\s+"
    r"(?P<unit>[A-Za-z]+)\s+(?P<sense>above|below)\s+(?P<frame>[^.]{3,120})",
    re.IGNORECASE)


def _stated_shift(text: str) -> tuple[float, str] | None:
    """The first shift onto a frame this can spell that a package's metadata states, as metres and the frame, or ``None``."""
    from .temporal import TemporalUnitsError, convert_units

    for match in _OFFSET_SENTENCE.finditer(" ".join(text.split())):
        frame = next((name for words, name in _FRAME_WORDS if words in match.group("frame").lower()), "")
        try:
            metres = convert_units(float(match.group("value")), match.group("unit"), "m")
        except TemporalUnitsError:
            continue
        if frame:
            return round(metres if match.group("sense").lower() == "above" else -metres, 4), frame
    return None


def _packages(source: Any) -> list[dict[str, str]]:
    """The metadata text of each item a layer's source read, as its package held it; none for a layer with no sidecar."""
    from trid3nt.sources.metadata import sidecar

    held = sidecar(source) if (source.get("metadata_uri") if isinstance(source, Mapping)
                               else getattr(source, "metadata_uri", None)) else None
    return [dict(item.get("package") or {}) for item in (held or {}).get("items") or []]


def _packaged_shifts(source: Any) -> list[tuple[float, str]]:
    """The shift each used item's own package states, read off the verbatim sidecar."""
    shifts = []
    for package in _packages(source):
        for text in package.values():
            found = _stated_shift(str(text))
            if found is not None:
                shifts.append(found)
                break
    return shifts


#: A package's own words that its depths hang below the water surface of the survey day, or that its Z is counted from a
#: normal pool stated at 0.0 ft: either is no elevation on the datum the points code.
_SURFACE_DEPTHS = re.compile(
    r"(?:referenced to|below|from)\s+(?:the\s+)?water surface|depths? on the date of survey", re.IGNORECASE)
_NORMAL_POOL_ZERO = re.compile(r"normal pool elevation[^.]{0,80}?\bis\s+0\.0", re.IGNORECASE)


def contradicted(source: Any) -> None:
    """Refuse a layer whose packages say its numbers are counted from a moving surface while its points code a datum.

    Only a datum the layer states is checked; an unstated one refuses by name where it is aligned."""
    if not datum_of(source):
        return
    for package in _packages(source):
        words = " ".join(re.sub(r"<[^>]+>", " ", text) for text in package.values())
        said = _SURFACE_DEPTHS.search(words) or _NORMAL_POOL_ZERO.search(words)
        if said:
            raise DatumError(
                "DATUM_CONTRADICTED",
                f"{_label(source)} codes the datum {datum_of(source)!r} on its points, while its package says "
                f"{said.group(0)!r}: that is not an elevation on that datum, and no file the package states vouches for it.")


def published_offset(source: Any) -> Offset | None:
    """The shift a source publishes about ITSELF, or ``None``.

    A district's project datum states its own height above a national frame in its package's metadata; no service serves
    it. A project datum slopes along the water, so several packages state several shifts and the layer's is their mean; shifts
    onto two frames refuse, one layer's zero reaching one frame."""
    metres = getattr(source, "datum_offset_m", None)
    if isinstance(source, Mapping):
        metres = source.get("datum_offset_m", metres)
    onto = (source.get("datum_offset_frame") if isinstance(source, Mapping)
            else getattr(source, "datum_offset_frame", None))
    if metres is not None and onto:
        return Offset(metres=float(metres), from_frame=datum_of(source),
                      to_frame=str(onto).strip(), source=f"{_label(source)}'s own metadata")
    shifts = _packaged_shifts(source)
    if not shifts:
        return None
    frames = sorted({frame for _, frame in shifts})
    # A shift states the project datum against a frame; a layer already read on that frame has been moved and is shifted by nothing.
    if any(names_frame(datum_of(source), frame) for frame in frames):
        return None
    if len(frames) > 1:
        raise DatumError(
            "DATUMS_DIFFER",
            f"the packages of {_label(source)} state their datum's shift onto {frames}, and one layer's zero reaches one "
            "frame; fetch a bbox one of them covers, or state since= to take one survey at a time.")
    values = [value for value, _ in shifts]
    mean = round(sum(values) / len(values), 4)
    if len(set(values)) > 1:
        from .run_notes import journal_note

        journal_note(f"{len(values)} packages state their datum's shift onto {frames[0]} - "
                     f"{', '.join(f'{v:+.4f}' for v in values)} m, {max(values) - min(values):.4f} m apart, a project "
                     f"datum sloping along the water - and the layer's shift is their mean {mean:+.4f} m.")
    return Offset(metres=mean, from_frame=datum_of(source), to_frame=frames[0],
                  source=f"{_label(source)}'s own package metadata")


def onto_frame(source: Any, frame: Any, *, offset: Any = None,
               code_prefix: str = "") -> Alignment:
    """Read ``source``'s elevations on the RUN's vertical frame, or refuse by name.

    A source already on it is not shifted; one publishing its own shift uses that, else
    ``offset``; a pair nothing measures refuses naming both. A run naming no frame asks nothing."""
    wanted = str(frame or "").strip()
    here = record_datum(source)
    if not wanted:
        return Alignment(datum=here, shift_m=0.0, note="")
    contradicted(source)
    onto = {"vertical_datum": wanted, "name": "the run's vertical frame"}
    # A zero the RECORD carries is stated by its features and not by the thing
    # holding them, so what is aligned says it out loud: a refusal that read the
    # holder would say a survey states no datum while its every row states one.
    stating = {"vertical_datum": here, "name": _label(source)} if here else source
    if not here or one_frame([here, wanted]):
        return align(stating, onto, code_prefix=code_prefix)
    bridge = published_offset(source) or offset_row(offset)
    return align(stating, onto, offset=bridge, code_prefix=code_prefix)


def measured_offset(source: Any, frame: Any, *, at: Any = None) -> Offset | None:
    """The offset between this source's zero and ``frame``, measured at the point :func:`offset_ask` names, or ``None`` where none is owed.

    Refuses by name where no grid, service or station publishes it."""
    ask = offset_ask(source, frame, at=at)
    if ask is None:
        return None
    from .datum_offset import datum_offset

    return datum_offset(ask["point"], ask["from_frame"], ask["to_frame"])


def offset_ask(source: Any, frame: Any, *, at: Any = None
               ) -> dict[str, Any] | None:
    """What an offset between this source's zero and ``frame`` is asked of, or ``None`` where none is owed.

    ``None`` when no row is owed, including when the service transforms neither frame:
    the alignment then refuses naming both. ``at`` is the question's SEED."""
    wanted = str(frame or "").strip()
    here = record_datum(source)
    if not wanted or not here or one_frame([here, wanted]):
        return None
    if published_offset(source) is not None:
        return None
    point = _point_of(source, at)
    served = served_frames()
    from_frame, to_frame = _as_served(here, served), _as_served(wanted, served)
    if point is None or not (from_frame and to_frame):
        return None
    return {"point": list(point), "from_frame": from_frame,
            "to_frame": to_frame}


def served_frames() -> tuple[str, ...]:
    """The frames the offset is measured between, lower-case."""
    from .datum_offset import served_frames as served

    return served()


def _as_served(datum: str, served: Sequence[str]) -> str:
    """This stated datum as the frame name the fetch knows, or "".

    The LONGEST frame the words name: LWD_IGLD85 names IGLD85, a different surface metres apart."""
    naming = [name for name in served if names_frame(datum, name)]
    return max(naming, key=len) if naming else ""


def _point_of(source: Any, at: Any) -> tuple[float, float] | None:
    """WHERE this source is asked for its offset: the point of its OWN footprint nearest the seed.

    It must be a point the source HAS data at, which a bbox centre or centroid need not be;
    with no seed the domain stands in, and a record with no layer is asked at the seed."""
    from shapely.ops import nearest_points

    seed = _seed_shape(at)
    if seed is None:
        return None
    footprint = _footprint(source)
    if footprint is None or footprint.is_empty:
        return (float(seed.x), float(seed.y)) if seed.geom_type == "Point" else None
    shared = footprint.intersection(seed)
    if shared.is_empty:
        near, _ = nearest_points(footprint, seed)
    else:
        near = (shared if shared.geom_type == "Point"
                else shared.representative_point())
    return float(near.x), float(near.y)


def _seed_shape(at: Any) -> Any:
    """What the ask is measured NEAREST TO: the question's seed, else the ground the run stands on."""
    from shapely.geometry import Point as _Point, box, shape

    from .point import lonlat_of

    seeded = lonlat_of(at)
    if seeded is not None:
        return _Point(*seeded)
    from .bound_domain import current_domain

    domain = current_domain()
    if domain is None:
        return None
    if domain.geometry:
        return shape(domain.geometry)
    return box(*(float(v) for v in domain.bbox)) if domain.bbox else None


def _footprint(source: Any) -> Any:
    """Where this source ACTUALLY holds data, as one EPSG:4326 shape, or ``None``.

    Read off the layer's valid-data mask, hull or shape: a file's rectangle claims nodata ground."""
    from shapely.geometry import shape
    from shapely.ops import unary_union

    from .geometry import artifact_class

    from .geometry import flatten_geometries, read_geometry_doc, source_uri
    from .user_input import UserInputError

    uri = source_uri(source)
    try:
        if artifact_class(uri) == "raster":
            from .domain import measured_footprint

            return shape(measured_footprint(uri, label="offset source"))
        parts = [shape(g) for g in flatten_geometries(read_geometry_doc(uri))]
    except (RuntimeError, UserInputError, OSError, ValueError):
        return None
    if not parts:
        return None
    merged = unary_union(parts)
    return (merged if merged.geom_type in ("Polygon", "MultiPolygon")
            else merged.convex_hull)
