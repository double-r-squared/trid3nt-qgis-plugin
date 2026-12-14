# Command line

`trid3nt` uses the SDK. A case is an id, a folder name under the case root, or a path to a case folder.

| Command | SDK call |
|---|---|
| `cases` | `list_cases()` |
| `cases new TITLE` | `create_case(TITLE)` |
| `cases rename CASE TITLE` | `rename_case(CASE, TITLE)` |
| `cases rm CASE` | `delete_case(CASE)` |
| `cases show CASE` | `case_overview(CASE)` |
| `cases export CASE [--light]` | `export_case(CASE, data=...)` |
| `models CASE` | `case_overview(CASE)["models"]` |
| `runs CASE` | iterate `Runs` |
| `logs CASE RUN [-v 0..2]` | `Runs.log`, formatted by `event_line` |
| `cancel CASE RUN [--force]` | `Runs.cancel` |
| `settings [NAME [VALUE]]` | `listing()` or `write_user()` |

Run commands resolve the existing case with `find_case`. Settings writes bind the person. Values accept JSON for lists, numbers and booleans; unquoted text is a string. JSON `null` clears a user setting. Other structured output is JSON.
