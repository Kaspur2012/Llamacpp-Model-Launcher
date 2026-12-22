# Changelog — v0.56 (2026-10-18)

> Release EXE: `run_app.exe` (rebuilt in `dist\` with the standard name)

## New Feature

### Strata inference engine support 🚀

The launcher now supports **Strata** (`serve/server.py` wrapper + `strata.exe` engine) alongside Llama.cpp and NInfer. Two example profiles ship in the default template and `model_file_examples.txt`:

- `Strata-Qwen3-IQ3_S` — normal (sampling-config) launch
- `Strata-Qwen3-IQ3_S-Greedy` — greedy launch (config without the sampling block)

Both run the venv Python + `serve\server.py --engine strata --config <json> --port 8081` directly — no .bat files, no elevation prompt.

**Launch (mirrors the Strata run scripts):**

- **Large pages without UAC** — before starting Strata, the launcher enables `SeLockMemoryPrivilege` + `SeIncreaseWorkingSetPrivilege` in its own token so the engine gets 2 MB pages. One-time setup: run `grant-large-pages.ps1` **as administrator once**, then log off/on. Until then Strata still runs, falling back to 4 KB pages with a warning in the output log.
- **Greedy config auto-heal** — if the greedy JSON is *missing*, the launcher regenerates it from the live config via `make-greedy-config.py` before launch (and aborts the launch if that fails). If the file exists it is used as-is — your direct edits are never overwritten.
- **Port conflict guard** — refuses to launch when the `--port` is already listening (the Strata wrapper auto-restarts its engine, so a second instance against a busy port leaves traces).
- **Ready detection** — the wrapper's `ready: http://...` line flips the status to LOADED and triggers Auto-Open of the Strata web app.

**Stop = full STOP-STRATA.bat replication.** The Stop button kills the wrapper tree first, then sweeps any leftover `strata.exe` / `strata-vision.exe` processes, then polls the port until it is free (up to 20 s), killing Strata/python holders and warning about unrelated ones — no auto-restart survivors, no port left busy.

**Strata Config (JSON) editor.** Selecting a Strata profile shows a **Strata Config (JSON)** section under the parameter editor that mirrors the profile's own config file exactly, as real editable rows in five groups:

- **Engine Args** — the `strata.exe` command line inside the JSON (`--max-context`, `--kv`, `--kv-grow`, `--vision`, `--spec`, `--adapt-*`, `--ple-io`...) with add/remove per row
- **Sampling** — `temperature`, `top_p`, `top_k`, `min_p`, `presence_penalty`, `repetition_penalty` (delete all rows = greedy decoding)
- **Config Settings** — `exe`, `cwd`, `gpu`, `port`, `reasoning_effort`, `layer_split`, `log`, `tokenizer`, `lib_dirs`... every top-level key
- **Vision** — the `strata-vision` block (`mmproj`, `model`, `cuda_device`, `max_tokens`...)
- **Engine Environment** — the `env` dict (`STRATA_PF_FUSED`...)

**Save to File** writes both targets: the JSON config (validated before writing; the previous version is kept as `<name>.json.bak`) and the models.txt plumbing. If the JSON write fails, nothing is saved — the two files never disagree. Types are preserved: booleans stay booleans, `port` stays a number, `gpu: [1]` stays an int list, env values stay strings.

**Unsaved config edits are live at launch.** Like llama.cpp profiles (which launch from the editor, not from the saved file), clicking **Load** on a Strata profile first writes any unsaved edits in the config editor to the JSON file — previous version kept as `.bak`, launch aborted if the write fails — so the engine starts with exactly what the launcher shows. That launch write is **provisional**: it only becomes permanent when you press **Save to File**. **Reset** restores the config as it was when the profile was selected (or last saved) *and* reverts the file to that state; choosing **Discard** (when switching profiles or exiting) reverts the JSON file too — unsaved edits never survive on disk.

**One Strata folder, many profiles.** A folder can now hold several model pairs (e.g. `strata-iq3_s.json` + greedy and `strata-unsloth-ud-q4_k_xl.json` + greedy) sharing one `make-greedy-config*.py` area. When a greedy config file is missing at launch, the launcher picks the generator that actually writes *that* file by matching the file name inside each `make-greedy-config*.py` — previously it always ran `make-greedy-config.py`, which for a second model family would regenerate the wrong config.

**Parameter browser for Strata** — a dedicated Strata flag set for `serve/server.py` (Engine & Config, Server, GPU & Memory, Advanced) plus five click-to-add groups of `strata.exe` engine flags condensed from its `--help` (Context & KV, Model & PLE, Speculative (MTP), Expert Cache & Adaptive, Prefill/Cache/GPU). Engine-arg additions land in the config's args section, not the command line.

**Notes**

- The Tuning Wizard is disabled for Strata profiles (its tuning lives in the JSON config).
- `--no-webui` is never injected into Strata commands.
- The command's `--port` is the real listening port; the JSON's `port` key is metadata for Strata's own setup/MCP tools — keep both in sync or delete the JSON one.

## Fixes & Improvements

### Llama.cpp / NInfer profiles load again (bare executable names)

The switch to direct `QProcess` launches that shipped with the Strata work broke llama.cpp (and NInfer) profiles: `QProcess.start()` resolves a bare executable name like `llama-server.exe` against the **launcher's** directory, *not* the server directory you pick — the old `.bat` round-trip used to resolve it via the working directory. The process failed to start silently: no output at all and the status stuck on **Loading...** forever.

- The executable is now resolved **before** launch: the profile's server directory first (adding `.exe` on Windows when needed), then `PATH`. Absolute paths are passed through untouched.
- A failed launch is now never silent: the output shows `[ERROR] Failed to start process: <exe>` with a hint about the Llama.cpp directory, the status flips to **Error**, and the buttons are re-enabled immediately.

### Unquoted model paths with spaces now parse correctly

A models-file line like `llama-server.exe -m D:\backup models\Qwen.gguf -c 4096` used to split the path into separate tokens. The parser now merges a run of unquoted tokens back into one path when the run starts with an absolute path and ends in `.gguf`/`.ninfer`. Quoted paths keep working as before.

### Duplicate profile names keep their own env/dir blocks

When two profiles shared an identical command (Duplicate + rename), each occurrence now keeps its own `env:`/`llamacppdir:` lines instead of the metadata being merged or landing in the wrong block. Command lines are recognized structurally (executable token / explicit path) rather than by name matching.

### GPU names containing commas no longer break detection

The `nvidia-smi` fallback parser took the *first* comma-separated field as the GPU name, so names containing commas (e.g. some NVIDIA RTX A-series readings) shifted the VRAM columns and produced malformed rows. The last two fields are now always the memory numbers and the name is everything before them; malformed lines are skipped with a log line instead of crashing detection.

### Tuning Wizard: honors your Min VRAM floor and stops thrashing

- The context-size search's safety stops used a hardcoded 600 MB free-VRAM floor; they now use the **Min VRAM (MB)** value you set in the summary panel.
- Fallback strategies (single-GPU failure → multi-CPU) now honor your target-context / Maximize selections instead of forgetting them.
- The per-level layer-drop loop was cut from 20 to 5 rounds — the inner `-ts` balancing already retries up to 50 times, and 20×50 full model loads per level could thrash the machine for hours on large models.

### Web UI checkbox fixes

- The **Enable Web UI** / **Auto-Open** checkboxes are restored to their previous state after the Tuning Wizard finishes (they were force-cleared and stayed off).
- Checkbox signal wiring switched from `stateChanged` (whose int value differs between Qt builds) to `toggled(bool)` in the left and summary panels — the "state == 2" checks silently misfired on some builds.
- Removed a broken `Resources/check.png` reference from the summary panel stylesheet.

### Output log stays fast on long runs

The server output viewer is now bounded (~200 K characters, trimmed on a line boundary down to ~100 K). Long server sessions no longer grow the document without limit and slow the UI.

## Technical Changes

- **New** `core/strata_config.py` — load/save the Strata JSON (utf-8-sig read, `indent=1` write, `.bak` backup, round-trip validation), split/merge between the JSON and editor sections with type-preserving coercion
- **New** `ui/strata_config_panel.py` — the five-section JSON config editor widget (rows, checkboxes for booleans, add/remove per section, unsaved-changes tracking)
- **New** `grant-large-pages.ps1` — one-time elevated setup that grants `SeLockMemoryPrivilege` + `SeIncreaseWorkingSetPrivilege` to your account via the LSA policy API (`-Revoke` to undo); log off/on afterwards
- `platform_utils.py`: `is_strata_command`/`is_strata_params` detection, `port_in_use`, `enable_large_page_privileges` (ctypes `AdjustTokenPrivileges`), `strata_full_stop` (STOP-STRATA replication), `regenerate_greedy_config`
- `command_builder.py`: `Serve Script` positional parameter preserved through parse→build; `_merge_path_tokens` for unquoted paths with spaces
- `model_manager.py`: `_is_command_line` structural detection; per-occurrence `env:`/`llamacppdir:` lists; Strata examples in `DEFAULT_TEMPLATE`
- `parameters_db.py`: `STRATA_PARAMETERS` (serve/server.py flags) + `STRATA_ENGINE_ARGS` (strata.exe flags, `target: strata_args`)
- `parameter_browser.py`: `set_mode('llama'|'ninfer'|'strata')`; Strata mode shows both Strata groups
- `right_panel.py`: embeds the Strata config panel (visible only for Strata profiles, mirrors the profile's own `--config` file); `.py` added to browse-able extensions
- `main_window.py`: Strata launch preflight (port guard, greedy regen-if-missing, privilege enable + log lines, unsaved config edits written to the JSON before launch), `ready:` line → LOADED, full-stop on unload, config saved before models.txt, wizard gate, engine-arg browser routing
- `main_window.py`: `_resolve_program()` — bare executables resolved against the server directory then `PATH` before `QProcess.start()` — plus an `errorOccurred` handler that turns `FailedToStart` into a visible Error status instead of a silent stuck Loading
- `system_analyzer.py`, `tuning_wizard.py`, `left_panel.py`, `summary_panel.py`: the fixes listed above

## 2026-12-03 — Local control endpoint: model swaps through the launcher 🤖

### New Feature

**The launcher can now be driven from the command line.** A loopback HTTP control endpoint (`http://127.0.0.1:8765`) lets `Swap-Model.ps1` (and any other local tool) start/stop engines *inside the launcher* instead of spawning a detached cmd window whose output nobody sees:

- `POST /start {"entry": "<profile name>", "port": <port>}` — selects the profile, frees the port, and loads the engine as the launcher's own child process. `port` rewrites `--port` for this launch only; the saved entry is untouched.
- `POST /stop` — the launcher's normal Stop (full Strata stop included).
- `GET /status` / `GET /entries` — current status (`loading` / `loaded` / `unloaded`), loaded entry, port, PID, and the full profile list.
- The GUI stays the source of truth: the load log, status colour and tokens/s are visible while the swap runs.

**Web UI is never enabled for swaps.** `Enable Web UI` and `Auto-Open Web UI` now default **off** and are persisted (`ui_options.json` next to `config.ini`), so a relaunch keeps your choice. A control-driven load additionally forces `--no-webui` for llama.cpp, strips `--open` from Strata, and never opens a browser — whatever the checkboxes say.

### Fixes & Improvements

- **No control-port hijacking.** Python's HTTP server sets `SO_REUSEADDR`, which on Windows lets a second process bind a port that is already listening — two launcher instances would silently share/hijack `:8765` and a swap could talk to the wrong window. The control server now refuses a taken port (fail-open: the launcher still starts, the endpoint just logs that it is not listening).
- **A failed bind no longer breaks the running launcher.** The bridge is installed only after the socket is successfully bound; previously a second instance that could not bind nulled the shared handler bridge and killed the first instance's endpoint.
- **Swaps can never hang on a dialog.** Load-abort paths (missing directory, empty command, busy port, greedy-regen failure, config-write failure) show a modal dialog for the user but log `[CONTROL] Load aborted: …` and return the reason in the JSON response when driven by the control endpoint — a modal dialog would freeze the GUI thread and the waiting HTTP request.
- **`/status` reports `loaded` for llama.cpp entries too** (falls back to the editor's `--port` when the engine is not Strata).
- **Swap suppression is unconditional** for control-driven loads (previously only when a port override was given).

### Technical Changes

- **New** `core/control_server.py` — loopback control endpoint: `ThreadingHTTPServer` on `127.0.0.1`, Host-header rebinding guard, daemon HTTP thread, `ControlBridge` Qt signal fan-out with FIFO answers
- `main_window.py`: control slots (`_ctl_start` / `_ctl_stop` / `_ctl_status`), `load_model(port_override=…, control=…)`, `_load_abort`, persisted UI options via `ui_options.json`, control server shutdown on close
- `left_panel.py`: `Enable Web UI` / `Auto-Open Web UI` default off

## 2026-12-07 — Reload a model after editing its config 🔁

### New Feature

**`POST /reload` — restart an entry only when its config actually changed on disk.** An agent (or the user)
edits a Strata JSON config; the running engine already read it, so nothing changes until restart. The
control endpoint now closes that loop:

- `POST /reload {"entry": "<name>", "force": <bool>, "port": <int>}` — with no entry it reloads whatever is
  currently loaded. The launcher fingerprints the entry's `--config` at load time; on reload it re-reads the
  file and compares. Unchanged → nothing is restarted. Changed → the engine is stopped and relaunched on the
  same port, and the response carries a structured `diff` of what moved (top-level keys plus added/removed
  `args` tokens).
- The editor panel is refreshed from the file before relaunching, so the provisional launch write can never
  clobber the on-disk edit the reload is meant to pick up.
- `Swap-Model.ps1 -Action Reload` wraps it: resolve the entry from the live port, call `/reload`, wait for
  readiness, and prove the session still lands on the canonical id — one command, no elevation, no
  scheduled task, works from a default sandbox.

### Fixes & Improvements

- **Status no longer trusts a stale log.** A GUI/manual load writes no `swap-log.tsv` row, so `Status`'s
  `ON NOW` (from the log) could contradict the live `ENGINE` model. Status now cross-checks the launcher's
  live `/status` and prefers it, printing an explicit `PROV-MISMATCH` line when the two disagree.
- **Reload never dead-ends on elevation.** With the launcher unreachable, `Reload` fails with a message
  naming the exact privileged fallback (`-Action SelfSwap -Entry <name> -ViaHelper`) instead of a raw
  `ELEVATION-DENIED` / named-pipe error.

## 2026-12-22 — Fixes from a full review 🔧

### Fixes & Improvements

- **Missing models file no longer stops the launcher.** The "Models File Not Found" dialog itself crashed;
  Browse and Cancel now work.
- **Swaps through `/start` wait for the old engine to exit.** The new engine was started before the old one's
  exit was registered, which could leave no model running.
- **Discard and Reset keep outside edits to a Strata JSON.** The launcher only takes back its own unsaved
  launch write; Reset shows the file as it is on disk.
- **`/reload` refuses on unsaved editor edits** (same rule as `/start`) instead of opening a dialog, and works
  on a launcher that has not loaded anything yet.
- **Unexpected errors are shown and logged** to `launcher-errors.log` in
  `%LOCALAPPDATA%\Llamacpp-Model-Launcher\` instead of closing the launcher silently.
- **Cancel on Add and Duplicate really cancels.** Add offers Save / Discard / Cancel; Duplicate offers
  Save / No (keep the changes only in the copy) / Cancel.
- **Deleting or saving a profile no longer leaves `env:` / `llamacppdir:` lines behind** on the profile above.
- **Strata numbers stay numbers** when a whole number is changed to a decimal (`1` to `0.7`).
- **`/status` reports `loaded` only when llama-server has finished loading**, not as soon as its port opens.
- **Flags updated for current llama.cpp (checked against b12675):** `--load-mode` replaces `--no-mmap` /
  `--mlock`, `--spec-draft-n-max` / `--spec-draft-n-min` replace `--draft` / `--draft-min`, and removed flags
  are gone from the parameter browser. Existing models files are not changed.

### Technical Changes

- `core/error_log.py` (new): exception hook, error log and startup-failure message, installed by `run_app.py`
- `main_window.py`: `_wait_for_process_exit()` used by `/start` and `/reload`; `_engine_is_ready()` for `/status`
- `platform_utils.py`: `http_health_ok()` checks llama-server's `/health`
- `model_manager.py`: save and delete share one rule for which lines belong to a profile (`_metadata_lines()`)
- `strata_config_panel.py` / `right_panel.py`: the launcher tracks its own provisional launch write
