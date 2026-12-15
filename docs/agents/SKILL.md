# TRID3NT case.py - agent skill

One case is one folder; its `case.py` is the model. Anything the plugin chat, a notebook, the CLI or an outside agent
does ends as lines in that file, and `python case.py` replays them. You may edit it in any way Python allows. This page
is how to do it with the SDK's own editor, and how to read what comes back.

## The loop

```python
from trid3nt import case, search, pick

c = case("my case")                                   # a bare name under the case root, or a path to a case folder
with c.bound():                                       # searches are held by the case as q1, q2, ...
    q1 = search("templates", "dye release in a river")        # ranked rows: k, name, what, READY | needs: x, why
    q2 = search("source", "terrain", context={"place": [-82.42, 42.97, -82.38, 43.01]})
    out = pick([                                              # ONE batch: every decision of this step
        {"search": "q1", "k": 1, "values": {"discharge": 56.6, "event_time": "2024-03-01T12:00:00Z"}},
        {"search": "q2", "k": 1, "on": "m.bed"},
    ])
    print(out.text)                                           # the plan's checklist, one row per open slot
```

1. `search(kind, words, context=...)` - kind is `source`, `templates`, `algorithms`, `settings` or `keywords`. One
   kind, short words, one need. Context: `place` (name, `[lon, lat]` or `[w, s, e, n]`), `window`, `class` for
   sources; `on` (a case.py variable) for algorithms; `module` for keywords. Read the rows; `help(name)` describes
   one entry exactly.
2. `pick(decisions)` - a LIST: everything this step decides goes in one batch. A decision is
   `{search: "q<n>", k | name, on, values, provenance}`. `k` is the rank the search showed, `name` the row's name;
   `on` is the variable (or `m.<slot>`) a source or algorithm pick assigns or pipes; `values` are typed values the
   person gave or the data derived (a value you leave out becomes `...`); `provenance` marks each value `stated`,
   `derived` or `template`. A decision never carries code.
3. The batch is written into case.py in order (a template first), then planned ONCE. The returned text is the plan:
   every slot's row - `resolved` (source and pin), `needs pick` (a ranked list), `needs value` (a `...` at its line),
   `refused` (code and sentence) or `blocked` (stands on an open row). The plan continues past a refusal, so one
   plan shows everything open.
4. Next batch: close the open rows (pick, state a value, fix a refusal). Repeat until every row is resolved.
5. `m.run()` (or the chat's `run`, then `wait`) is the one run gate: yes or no, never a choice of data.

Nothing chooses for you: a search lists, you pick. An automatic mode answers only the yes/no of the run gate.

## case.py forms

A pick writes the exact form; the plan makes no further edit to the line.

```python
m = c.model('telemac_dye_release')  # rank 1 of 4: <what the template answers>
m.release = ...                      # a required input left open
m.discharge = 56.6
bed = find('terrain', place=[-82.42, 42.97, -82.38, 43.01]).fetch('usgs.three_dep.one_3_arcsec', ...)  # rank 1 of 6: <what it is>
m.bed = bed
bed = bed.pipe(interpolate_surface, max_distance=20)   # rank 2 of 5: <what it does>
result = m.run(settings={'FILL_MAX_DISTANCE': 30})
m['LAW OF BOTTOM FRICTION'] = 2                         # a keyword is one assignment
```

- A choosing verb takes a rank or a name: `.fetch(1)`, `.fetch('usgs.three_dep.one_3_arcsec')`, `.pipe(2)`,
  `c.model('...')`, `.pick(k)`. A rank typed by hand is rewritten to the name with its rank comment by the next plan,
  so the file replays without the search, the ranking or the words that produced it.
- The `# rank k of n` comment is provenance: the entry's name, never its rank, decides what runs.
- A free-standing `find(...).fetch(...)` at case scope resolves without a model, and a variable whose class matches a
  template slot is bound as `m.<slot> = <variable>` (the line is written).
- A place stated in `find` is longitude/latitude (EPSG:4326) unless it names its CRS. With no place the case's
  pinned bbox is used; with none pinned the source refuses. A window is never defaulted.
- Every value is stated or refused: no engine value is invented. A required input with no real source stays `...`.

## Editing rules

- Edit the smallest span. Do not reformat the file or rename `c`, `m` or `bed`; the editor finds them by assignment.
- One model per case. A different model is a new case (`CASE_MODEL_CONFLICT`).
- `...` means "not decided". The plan lists it as `needs value` (`CASE_VALUE_REQUIRED`) and never runs it.
- Settings go on the run call (`m.run(settings={...})`); a person-only setting (keys, paths) is refused.
- Keep `if __name__ == "__main__":` with the `m.run()` call; inserted lines go before it.
- If the file changes under an edit the editor refuses (`CASE_SCRIPT_CHANGED`): read it again and redo the edit.
- Logic the commands do not express (custom code, an algorithm the search does not list) is plain Python in case.py;
  never widen a `values` entry to carry code.

## Refusals

A refusal is a typed code with a sentence and, where one exists, the list to choose from. Read the sentence; the code
tells you which row of the plan to act on.

| code | meaning | act |
| --- | --- | --- |
| `PICK_SEARCH` | no such search handle, or none of that kind | `search` first; use a handle the case holds |
| `PICK_RANK`, `PICK_NAME` | the rank is outside the rows, or no row has that name | choose from the listed options |
| `PICK_FIELD`, `PICK_VALUES`, `PICK_EMPTY` | a decision field that is not allowed, a bad `values`, an empty batch | fix the decision; nothing was edited |
| `PICK_ON` | a source or algorithm pick without a variable to assign or pipe | state `on` (and pick the source first for an algorithm) |
| `PICK_RUN` | a settings pick needs exactly one `m.run(...)` | state one run call |
| `PICK_UNBOUND` | a pick outside `with case.bound():` | bind the case |
| `CASE_VALUE_REQUIRED` | a `...` is still in case.py | state the value |
| `CASE_CHOICE_RANK` | a rank is outside the ranked list (the list is in the sentence) | pick a listed rank or name |
| `CASE_CHOICE_SPAN` | the choosing call is not in a form the editor can rewrite | state the call directly in case.py |
| `CASE_SCRIPT_CHANGED` | case.py changed while it was being edited | re-read and redo |
| `CASE_SCRIPT_REQUIRED`, `CASE_SCRIPT_MODEL_REQUIRED` | no case.py, or no model declared in it | pick a template first |
| `CASE_REVIEW_EXHAUSTED`, `SCRIPT_DECK_STALE` | case.py, its lock or the deck changed between plan and run | plan and run again |
| `KEY_REQUIRED`, `KEY_REJECTED` | a source needs a key | the person adds it in the plugin Settings (Keys) |
| `BED_WET_HOLE` (and its kin) | the bed leaves part of the water unmeasured | add a surface, state an interpolation, or acknowledge it in case.py |
| `COVERAGE_ACK_STALE` | an acknowledgement no longer matches the input | acknowledge again |
| `UPSTREAM_DOWN` and other source codes | a source failed; its own code and message follow | pick another row, or retry |
| `RUN_NOT_FOUND` | `wait` names a run the case does not hold | use the id `run` returned |
