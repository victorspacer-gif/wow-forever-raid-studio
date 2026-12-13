# WoW Forever Raid Studio — CLA + RPB desktop app

A local Tkinter workbench inspired by Auto_tool: dark panels, workflow tabs, color-coded actions and live status. It is a separate application; it does not import or run Auto_tool. No Hermes, macros, Google account or external upload service is needed. Both outputs are ordinary `.xlsx` files.

## Start the app

- **Windows:** Install [Python 3.11+](https://www.python.org/downloads/windows/) with the Tcl/Tk and launcher options, extract the ZIP to a writable folder, and double-click **`Start Raid Studio.pyw`**. The first run opens a graphical setup window and installs Python dependencies into `.venv/`. Subsequent launches go directly to the app. No `.bat` is required. If file association is missing, run `py -3 "Start Raid Studio.pyw"` from the extracted folder.
- **Linux / macOS:** Use Python 3.11+ with Tkinter, `venv` and `ensurepip`, then run `python3 "Start Raid Studio.pyw"` from the extracted folder. On distributions where Tkinter is packaged separately, install the distro's Python Tk package first.
- **Optional native executable:** On Windows, double-click **`build.bat`** (or run `py -3 build_app.py`) and choose a build option: `1` fast, `2` clean, `3` clean + reinstall dependencies, `4` fast without opening the output folder. CLI flags `--clean`, `--install-deps`, `--upgrade-pip`, `--no-open`, `--zip`, `--dist-dir`, and `--work-dir` are also supported. The build installs PyInstaller into the selected Python, refuses to overwrite a running instance, and verifies the produced executable and bundled data. `--zip` also writes a complete distributable ZIP. Open `dist/WoW Forever Raid Studio/WoW Forever Raid Studio.exe` and keep the full directory together. Build on the target OS; Linux cannot produce a Windows executable with this recipe.

## Single report

1. Paste your **Warcraft Logs v1 API key** in the masked field. It is kept in memory only. There is no .env editing or saved key. Do not paste an OAuth client secret into this field.
2. Paste a report URL or its 16-character ID. Bare IDs default to WoW Forever; use a full URL for another supported branch. Generate **CLA + RPB**. Full single exports include the entire report, irrespective of URL view filters.
3. Use the bottom buttons to open CLA, RPB or the folder. Use **Activity log** for progress or errors. Only the Warcraft Logs API receives the key; exports are not uploaded. A first download can take several minutes. Repeat exports reuse saved caches unless **Force refresh** is checked. **Offline** requires compatible `<report ID>.json` files in the chosen cache folder and no key.

Default cache and output folders are under `%LOCALAPPDATA%/WoW Forever Raid Studio` (Windows), `~/Library/Application Support/WoW Forever Raid Studio` (macOS), or `${XDG_DATA_HOME:-~/.local/share}/wow-forever-raid-studio` (Linux). Change either in the **Folders** tab; folder overrides last for the current session.

### Mana-potion evidence and healer timeline

Both workbooks include two mana tabs for WoW Forever and TBC:

- **Mana potions** — filter by player, pull or tier. A completed cast and its matching mana gain are one use. Tier comes from the use spell ID, not the gain size or the change between nearby pool readings. If items share an effect, the sheet lists the possibilities rather than claiming an exact item. Logged change and waste are separate columns.
- **Mana timeline** — observed boss-pull mana for players in the Healer role. Cast samples keep the recorded cap and optional cast cost. Mana gains belong to the recipient and can appear without a pool reading.


Older caches are still readable. Known effects can count as uses even if the old cache omitted the gain type; they are marked **Legacy effect only** when no cast is recorded, and their mana details stay blank. Check **Force refresh** to collect those fields. Live coverage was checked on v1; the v2 CLI requests detailed resources, but the Forever v2 event shape has not been verified live.

## Merge two raid teams

1. Open **Merge two teams**, paste the independent Team A and Team B report links or IDs, and click **Match raids**. On an uncached report this first loads only the fight index.
2. Select a row with the **same numeric fight-zone ID** in both reports. The app shows each team's boss pulls and how many distinct encounter IDs overlap. The summary zone ID can differ: Forever Hyjal Summit may display report zone `3002` and fight zone `2981`, with subzone labels such as The Undergrove under the same fight-zone ID. The merge uses the selected numeric fight-zone ID, including its trash and alternate subzone labels, and excludes other IDs. By default, all fights in the selected zone are retained, including trash and bosses only one team pulled. Check **Shared bosses only** to retain every kill and wipe on boss encounter IDs present in both teams and exclude trash and one-team bosses. Counts are never equalized. The checkbox is off on startup.
3. Click **Generate combined CLA + RPB**. The app downloads any uncached event streams, remaps every report-local fight and actor ID, and generates one combined workbook pair. Players retain `[A]` or `[B]` tags; two identically named players are not silently collapsed. The app refuses the same report twice, unsupported games, and suspected double-logging based on overlapping boss pull times and shared rosters. Use independent team logs, not overlapping perspectives of the same raid. Duplicate protection is conservative, not a guarantee for incomplete/anonymized logs.

Filtered outputs end in `_SharedBosses.xlsx`, so they do not overwrite the full-zone pair. Both outputs include **Merge sources** (scope, URLs, source fight IDs, clickable original pulls and real UTC start times) and **Raid match** (boss encounter IDs and each team's pulls and kills). Combined CLA lists the latest captured boss gear separately for A and B. A then B is an analysis order, not an assertion that the raids happened sequentially. Some WCL whole-report activity percentages are omitted rather than copied into a selected-zone merge. The source reports are never edited or re-uploaded.

Verified example: `nbWtLVMfZ9FNyxDm` + `Jj43FCn9rhZcDpyd`, fight zone **2981**. CLA and RPB retain source-local results and the older consumable family colors and prep grades. See `Forever-consumables.md` for catalog scope and evidence.

## Test from source

With dependencies installed, use `PYTHONPATH=exporter python3 -m unittest discover -s tests -v` on a POSIX system. In PowerShell set `$env:PYTHONPATH = 'exporter'` then `py -3 -m unittest discover -s tests -v`. Desktop assertions require a display (Xvfb works on Linux). Cached UI acceptance: `PYTHONPATH=. python3 tests/ui_acceptance.py CACHE_DIR OUTPUT_DIR`; this expects the two example report caches. No credentials or report data are bundled.
