"""Data sources, one package per source row, laid out by publisher (``<publisher>/<dataset>[/<layer>]``).

Shared cross-publisher helpers live at this level; everything else is under a publisher folder."""

# A declaration cannot say what a named hook beside it says. A hand-rolled reader is a SECOND
# fetcher with its own retry, error vocabulary and provenance, out of reach of the guards that make a fetch honest.
