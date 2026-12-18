# WoW Forever Raid Studio — CLA + RPB desktop app

A local Tkinter workbench inspired by Auto_tool: dark panels, workflow tabs, color-coded actions and live status. It is a separate application; it does not import or run Auto_tool. No Hermes, macros, Google account or external upload service is needed. Both outputs are ordinary `.xlsx` files.

## Start the app

- **Windows:** Install [Python 3.11+](https://www.python.org/downloads/windows/) with the Tcl/Tk and launcher options, extract the ZIP to a writable folder, and double-click **`Start Raid Studio.pyw`**. The first run opens a graphical setup window and installs Python dependencies into `.venv/`. Subsequent launches go directly to the app. No `.bat` is required. If file association is missing, run `py -3 "Start Raid Studio.pyw"` from the extracted folder.
- **Linux / macOS:** Use Python 3.11+ with Tkinter, `venv` and `ensurepip`, then run `python3 "Start Raid Studio.pyw"` from the extracted folder. On distributions where Tkinter is packaged separately, install the distro's Python Tk package first.
- **Optional native executable:** On Windows, double-click **`build.bat`** (or run `py -3 build_app.py`) and choose a build option: `1` fast, `2` clean, `3` clean + reinstall dependencies, `4` fast without opening the output folder. CLI flags `--clean`, `--install-deps`, `--upgrade-pip`, `--no-open`, `--zip`, `--dist-dir`, and `--work-dir` are also supported. The build installs PyInstaller into the selected Python, refuses to overwrite a running instance, and verifies the produced executable and bundled data. `--zip` also writes a complete distributable ZIP. Open `dist/WoW Forever Raid Studio/WoW Forever Raid Studio.exe` and keep the full directory together. Build on the target OS; Linux cannot produce a Windows executable with this recipe.

## Single report

1. Paste your **Warcraft Logs v1 API key** in the masked field. It is kept in memory only. There is no .env editing or saved key. Do not paste an OAuth client secret into this field.
2. Paste a report URL or its 16-character ID. Bare IDs default to WoW Forever; use a full URL for another supported branch. Leave **Export scope** on **Full report (all fights)**, or click **Look up zones** and choose a zone by name and numeric fight-zone ID. Then click **Generate CLA + RPB**. URL view filters are ignored. A zone export includes all fights with the selected ID, including trash, and adds `_Z<ID>` to both filenames so it does not overwrite the full export.
3. Use the bottom buttons to open CLA, RPB or the folder. Use **Activity log** for progress or errors. Only the Warcraft Logs API receives the key; exports are not uploaded. A first download can take several minutes. Repeat exports reuse saved caches unless **Force refresh** is checked. **Offline** requires compatible `<report ID>.json` files in the chosen cache folder and no key.

Default cache and output folders are under `%LOCALAPPDATA%/WoW Forever Raid Studio` (Windows), `~/Library/Application Support/WoW Forever Raid Studio` (macOS), or `${XDG_DATA_HOME:-~/.local/share}/wow-forever-raid-studio` (Linux). Change either in the **Folders** tab; folder overrides last for the current session.

### Mana-potion evidence and healer timeline

Both workbooks include two mana tabs for WoW Forever and TBC:

- **Mana potions** — filter by player, pull or tier. A completed cast and its matching mana gain are one use. Tier comes from the use spell ID, not the gain size or the change between nearby pool readings. If items share an effect, the sheet lists the possibilities rather than claiming an exact item. Logged change and waste are separate columns.
- **Mana timeline** — observed boss-pull mana for players in the Healer role. Cast samples keep the recorded cap and optional cast cost. Mana gains belong to the recipient and can appear without a pool reading.


Older caches are still readable. Known effects can count as uses even if the old cache omitted the gain type; they are marked **Legacy effect only** when no cast is recorded, and their mana details stay blank. Check **Force refresh** to collect those fields. Live coverage was checked on v1; the v2 CLI requests detailed resources, but the Forever v2 event shape has not been verified live.

Use **Force refresh** on older v1 caches before relying on death totals. Those caches may have counted Hunter Feign Death as a real death because they did not retain the flag used by Warcraft Logs.

## Merge reports

Open **Merge reports** and start with two report links or IDs. Choose a mode before clicking **Generate combined CLA + RPB**:

- **Split-night (same team):** Use complementary logs for one shared raid zone, for example when a logger stops and another takes over. Start with Reports A and B, then click **+ Add report** for each extra log (up to 20 total). Click **Look up shared zones** and select a numeric fight-zone ID found in every report. This keeps unique bosses, wipes, and trash from all logs in that zone; no shared boss is required. If multiple logs record the same pull, the merge keeps the recording with more coverage. For comparable windows it prefers a recorded kill, then the log with more fights in the selected zone. **Overlap decisions** in both workbooks shows what was kept or omitted, why, and links to both originals.
- **Same team (all fights):** Combine several nights from one roster into a single CLA and RPB pair, even across zones. Enter Reports A and B, then click **+ Add report** for each extra log (up to 20 total). With three or more reports, the app sorts them by UTC report start. **Look up shared zones** is available for reference; it is optional and does not narrow the all-fights export. Use non-overlapping original logs; for overlapping recordings of the same zone, use Split-night instead.
- **Independent teams** (default): Use two different WoW Forever teams. Click **Look up shared zones** and choose a zone with boss pulls in both reports. By default this keeps the whole zone, including trash and bosses only one team pulled. Check **Shared bosses only** to keep every kill and wipe on encounter IDs present in both reports and exclude other bosses and trash. Pull counts are never equalized. Players keep `[A]` or `[B]` tags even when names match. CLA shows captured boss gear separately for A and B. Reduced outputs end in `_SharedBosses.xlsx` so they do not overwrite the full-zone pair.

Both same-team modes reconcile unambiguous matching characters and require all reports to come from the same supported game (WoW Forever or TBC Classic; use full URLs for TBC). The app rejects duplicate report IDs. Split-night compares encounter IDs, real fight times, and pull rosters, so a later attempt on the same boss stays separate. Confirmed duplicate pulls contribute events from one recording only. If two retained fights both contain events in the same real time window and their rosters cannot be separated, the app stops the export and identifies both recordings rather than risk inflating deaths, damage, healing, interrupts, or casts. Separate teams can still play in parallel, and safe but inconclusive Split-night matches appear on **Overlap review**. **Same team (all fights)** requires non-overlapping fights; use Split-night to handle duplicate recordings in one zone.

Lookup reads only the fight index before export. It matches **numeric fight-zone IDs**, not display names or the report's summary zone: Forever Hyjal Summit may have report zone `3002` and fight-zone ID `2981`, with labels such as The Undergrove under that same fight-zone ID. Changing a report input, access settings, cache folder or merge mode clears the corresponding zone choices; look up the zones again before a scoped export.

Both combined workbooks include **Merge sources** (scope, URLs, source fight IDs, clickable original pulls and real UTC start times) and **Raid match** (boss IDs and pulls/kills from each source). The timeline follows the listed source order for analysis, not as a measure of actual elapsed time. Whole-report WCL activity percentages are omitted from combined exports. Source reports are never edited or re-uploaded.

Verified independent-team example: `nbWtLVMfZ9FNyxDm` + `Jj43FCn9rhZcDpyd`, fight zone **2981**. CLA and RPB retain source-local results and the older consumable family colors and prep grades. See `Forever-consumables.md` for catalog scope and evidence.

## Test from source

With dependencies installed, use `PYTHONPATH=exporter python3 -m unittest discover -s tests -v` on a POSIX system. In PowerShell set `$env:PYTHONPATH = 'exporter'` then `py -3 -m unittest discover -s tests -v`. The desktop regressions need a display and use synthetic caches to exercise the UI and reopen both exports. On headless Linux, run `PYTHONPATH=exporter xvfb-run -a python3 -m unittest discover -s tests -v`. For optional acceptance with the two real example report caches, run `PYTHONPATH=. python3 tests/ui_acceptance.py CACHE_DIR OUTPUT_DIR`. No credentials or report data are bundled.
