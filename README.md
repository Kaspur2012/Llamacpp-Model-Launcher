Llamacpp-Model-Launcher

The Llamacpp-Model-Launcher is a desktop application designed to simplify the process of managing and running your language models. It replaces the need for typing lengthy and complex commands into a terminal with an intuitive, point-and-click interface. You can easily manage, edit, delete, duplicate, and run all your language models.

**Supported Platforms:** Windows (NVIDIA CUDA) and macOS (Apple Silicon with Metal).

![alt text](https://github.com/Kaspur2012/Llamacpp-Model-Launcher/blob/main/Main_UI.PNG)

Features
<details>
<summary><strong>✅ Core Functionality & Model Management</strong></summary>


*   Graphical Front-End: A robust and intuitive GUI for managing and launching llama-server.exe instances.

*   One-Click Model Loading: Load and unload models with a single click, eliminating manual command-line work.

*   Centralized Dashboard: Manage all your model configurations from a single, organized interface.

*   Add, Duplicate, Delete: Easily create new configurations from a template, duplicate existing ones to experiment, or delete them safely with a confirmation prompt.

*   Save to File: All changes are saved to your models.txt file, keeping your configurations portable and easy to back up.

*   Reset Changes: Instantly discard any unsaved modifications and revert to the last saved state.

</details>

<details>
<summary><strong>⚙️ Powerful Parameter Editing & Discovery</strong></summary>



*   Interactive Parameter Browser: A built-in, searchable library of Llama.cpp parameters, complete with descriptions and organized into collapsible categories (e.g., Sampling, GPU, Context).
	*   thanks https://x.com/unmortan for the info/code/design inspiration
	*   https://www.reddit.com/r/LocalLLaMA/comments/1opx9k2/comment/nnf2gr9/?context=1

*   One-Click Parameter Addition: Add parameters from the browser to your model with a single click.

*   Live Search & Filtering: Instantly find parameters by name, description, or command-line flag (e.g., --top-k).

*   Dynamic Parameter Editor: The editor automatically provides the right tool for each parameter, including text fields, checkboxes, and dropdown menus.

*   Integrated File Browsers: Convenient "Browse..." buttons for path-based parameters like --model and --mmproj.

*   Smart Duplicate Handling: The app intelligently handles parameters that can be used multiple times (like -ot) by asking for confirmation first.

</details>

<details>
<summary><strong>🖥️ Process Management & User Experience</strong></summary>


*   Responsive, Non-Blocking UI: The application remains fully responsive while models are loading or running.

*   Real-Time Server Output: View the live, scrolling output from the llama-server.exe process directly within the app.

*   Clear Status Indicator: A color-coded status indicator shows the server's state at a glance (Loaded, Unloaded, Loading, or Error).

*   Auto-Open Web UI: Optionally, automatically launch the Llama.cpp web interface in your browser once the server is ready.

*   Unsaved Changes Prompts: Prevents accidental data loss by prompting you to save changes before switching models or exiting.

*   Persistent Path Configuration: Your Llama.cpp directory and models file paths are saved and loaded automatically on startup.

*   Path Validation: The UI gives instant visual feedback if configured paths are invalid.

*   Clean and Modern UI: A dark-themed, user-friendly interface designed for clarity and ease of use.

</details>

<details>
<summary><strong>⚙️ Automated Performance Tuning Wizard - WIP</strong></summary>


*   Intelligent System Analysis: Automatically scans your unique hardware configuration (NVIDIA GPUs, CPU, System RAM) to understand its capabilities.

*   Deep Model Inspection: Performs a quick, minimal load to extract critical metadata directly from your GGUF model, like total layer count, max context, and correct GPU device order.

*   Optimal Offload Strategy: Determines the best way to distribute the model's layers across your GPU(s) and CPU.
    *   Features tailored strategies for Single-GPU, Multi-GPU (VRAM Only), and Multi-GPU with CPU Offload.
    *   Includes specialized logic to handle the unique requirements of both Dense and Mixture of Experts (MoE) architectures.

*   Context Size Maximization: After finding the best offload configuration, it runs an adaptive search to discover the largest possible context size (-c) your system can handle without running out of memory.

*   Final Benchmark & Results: Once all parameters are optimized, it runs a final performance test to measure the average tokens per second, giving you a concrete measure of the final performance.

*   Ready-to-Use Output: The result is a single, optimized command line, benchmarked and ready to be saved for immediate use.

*   All files are under Experimental folder.

</details>

<details>
<summary><strong>⚙️ Tuning Overall Process - WIP</strong></summary>

```mermaid
flowchart TD
    %% --- STYLING ---
    classDef process fill:#2b2b2b,stroke:#fff,stroke-width:2px,color:#fff;
    classDef decision fill:#5e3a00,stroke:#ff9e16,stroke-width:2px,color:#fff;
    classDef success fill:#1b4d1b,stroke:#4caf50,stroke-width:2px,color:#fff;
    classDef failure fill:#4d1b1b,stroke:#ff4c4c,stroke-width:2px,color:#fff;
    classDef logic fill:#0e3a5e,stroke:#4a9eff,stroke-width:2px,color:#fff,stroke-dasharray: 5 5;

    %% --- START ---
    Start([Start Tuning Wizard]):::process --> Phase1
    
    %% --- PHASE 1 & 2: SETUP ---
    subgraph Phase1_2 [Phase 1 & 2: Analysis & Probe]
        direction TB
        Phase1[Extract Metadata]:::process -->|Get Layers & Max Ctx| P2_Probe
        P2_Probe[Probe KV Cache Cost]:::process -->|Test -ngl 1, -c 4096| CalcCost
        CalcCost[Calculate MB per Token]:::logic --> UserUI
        UserUI[/User Selects Strategy & Goal/]:::process
    end

    UserUI --> Phase3_Decision

    %% --- THE CORE ENGINE (REUSABLE) ---
    subgraph TSEngine [The Core: TS Balancing Engine]
        direction TB
        desc_ts[Used by all strategies to run a test]
        RunTest[Run Server & Load Model]:::process
        RunTest --> IsSuccess{Success?}:::decision
        
        IsSuccess -- Yes --> ReturnSuccess([Return Params]):::success
        IsSuccess -- No --> ErrorType{Error Type?}:::decision
        
        ErrorType -- Resource Guard --> ReturnFail([Fail: System RAM Full]):::failure
        ErrorType -- Generic/Timeout --> ReturnFail
        ErrorType -- OOM --> CheckDevice{Failing Device?}:::decision
        
        CheckDevice -->|Primary GPU| ShiftLoadSec[Shift 0.02 Load to Secondary]:::logic
        CheckDevice -->|Secondary GPU| ShiftLoadPri[Shift 0.02 Load to Primary]:::logic
        
        ShiftLoadSec --> CheckPingPong{Ping-Pong detected?}:::decision
        ShiftLoadPri --> CheckPingPong
        
        CheckPingPong -- No --> RunTest
        CheckPingPong -- Yes --> Midpoint[Attempt Midpoint Refinement]:::logic
        Midpoint --> RunTestMid[Run One-Shot Test]:::process
        RunTestMid --> FinalCheck{Success?}:::decision
        FinalCheck -- Yes --> ReturnSuccess
        FinalCheck -- No --> ReturnFail
    end

    %% --- PHASE 3: OFFLOAD STRATEGY ---
    Phase3_Decision{Offload Strategy?}:::decision
    
    %% 3A: Single GPU
    Phase3_Decision -- Single GPU --> StratSingle
    StratSingle[Set -ngl 99, -sm none]:::process --> TSEngine
    
    %% 3B: Multi VRAM
    Phase3_Decision -- Multi VRAM --> StratMultiVRAM
    StratMultiVRAM[Calc 'Primary First' Split]:::logic --> SetSplit[Set -ngl 99, -ts calc]:::process
    SetSplit --> TSEngine
    
    %% 3C: Multi CPU (Dense)
    Phase3_Decision -- Multi CPU (Dense) --> StratDense
    subgraph Strategy_Dense [Strategy: Dense w/ CPU Offload]
        StratDense --> PredictNGL[Predict Optimal NGL based on VRAM]:::logic
        PredictNGL --> TestPred[Test Predicted NGL]:::process
        TestPred --> TSEngine
        
        TSEngine -- Success --> GreedyFill[Greedy Fill: +2 Layers Loop]:::logic
        GreedyFill -->|Until Fail| BestGreedy([Found Max NGL]):::success
        
        TSEngine -- Fail --> Recovery[Recovery: Drop Layers Loop]:::logic
        Recovery -->|Until Stable| Climb[Recovery Climb: +1 Layer]:::logic
        Climb --> BestRec([Found Max NGL]):::success
    end

    %% 3D: Multi CPU (MoE)
    Phase3_Decision -- Multi CPU (MoE) --> StratMoE
    subgraph Strategy_MoE [Strategy: MoE w/ CPU Offload]
        StratMoE --> CoarseSearch[Coarse Search: Test -ncmoe 0, 5, 10...]:::process
        CoarseSearch -->|Fail on GPU X| Crossover[Found Crossover Point]:::logic
        Crossover --> FineTune[Fine Tune Loop]:::process
        FineTune -->|Incr -ncmoe| TSEngine
        TSEngine -->|Success| FoundMoE([Optimal -ncmoe & -ts]):::success
    end

    %% --- PHASE 4: CONTEXT ---
    BestGreedy --> Phase4_Check
    BestRec --> Phase4_Check
    FoundMoE --> Phase4_Check
    ReturnSuccess --> Phase4_Check
    
    subgraph Phase4 [Phase 4: Maximize Context]
        Phase4_Check{Maximize Context?}:::decision
        Phase4_Check -- No --> Phase5
        Phase4_Check -- Yes --> DoubleLoop[Doubling Loop: 4k, 8k, 16k...]:::process
        
        DoubleLoop --> PredictDrop[Predictive Layer Drop]:::logic
        PredictDrop -->|Reduce -ngl / Incr -ncmoe| RunCtxTest
        RunCtxTest --> TSEngine
        
        TSEngine -- Success --> DoubleLoop
        TSEngine -- Fail --> BinSearch[Binary Search Refinement]:::process
        BinSearch --> FinalCtx([Final Context Params]):::success
    end

    %% --- PHASE 5: BENCHMARK ---
    FinalCtx --> Phase5
    Phase5[Phase 5: Benchmark]:::process --> RunBench[Run 3x API Requests]:::process
    RunBench --> CalcTPS[Calculate Avg TPS]:::logic
    CalcTPS --> End([Save & Finish]):::success
```
</details>


## Running the Application

There are three ways to run this application:

<details>
<summary><strong>Method 1: Run from Python Source (macOS)</strong></summary>

1.  **Install llama.cpp** (if not already installed):
    ```bash
    brew install llama.cpp
    ```
2.  **Clone the repo and set up the environment**:
    ```bash
    git clone https://github.com/NeshaLe/Llamacpp-Model-Launcher.git
    cd Llamacpp-Model-Launcher
    python3 -m venv venv
    source venv/bin/activate
    pip install PyQt6 psutil requests
    ```
3.  **Run the app**:
    ```bash
    python run_app.py
    ```
4.  **First-time setup in the UI**:
    *   Set **Llama.cpp Directory** to `/opt/homebrew/bin`
    *   Set **Models File** to a `.txt` file with your model configs (see `model_file_examples.txt` for macOS examples)

**Optional:** Add a shell alias to launch from anywhere:
```bash
echo 'alias llama-launcher='"'"'cd "/path/to/Llamacpp-Model-Launcher" && source venv/bin/activate && python run_app.py'"'"'' >> ~/.zshrc
```
</details>

<details>
<summary><strong>Method 2: Run from Python Source (Windows)</strong></summary>

1.  **Install Dependencies**: The application requires the PyQt6 library. Install it using pip:
    ```bash
    pip install PyQt6 psutil requests pynvml
    ```
2.  **Run the Script**: Save the application code as a Python file (e.g., Llama_Model_Loader.py, parameters_db.py, model_file_examples.txt in the same directory) and run it from your terminal or preferred code editor.
</details>

<details>
<summary><strong>Method 3: Compile to a Standalone Executable (.exe) (Windows)</strong></summary>

I have uploaded the latest exe file but it is highly recommended you build it yourself.

This method packages the application into a single `.exe` file that can be run on any Windows machine without needing Python installed.

1.  **Install PyInstaller**: This module handles the compilation process. Install it using pip:
    ```bash
    pip install pyinstaller
    ```
2.  **Run the Command**: Open a terminal in the directory where you saved the Python script. Run the following command:
    ```bash
    pyinstaller --onefile --windowed --icon=C:\path\to\your\icon.ico your_script_name.py
    ```
    *   `--onefile`: Packages everything into a single executable file.
    *   `--windowed`: Prevents a console window from appearing when you run the app.
    *   `--icon`: (Optional) Sets a custom icon for the executable. You can omit this flag if you don't have an `.ico` file.

After the command completes, you will find your standalone `.exe` file inside a new `dist` folder.
You can create your own model_file.txt from scratch or save the model_file_examples.txt from this repo as a reference for edit/duplication, you can alway delete any unwanted model out from it.
</details>


##   Local Control Endpoint (automation / agents)

While the launcher is running it listens on `http://127.0.0.1:8765` (loopback only, no elevation needed), so scripts and AI agents can drive it directly:

*   `GET /status`, `GET /entries`, `POST /start`, `POST /stop` — the swap contract used by `Swap-Model.ps1 -ViaLauncher`.
*   **`POST` calls need a token**: send `X-Launcher-Token` with the contents of `%LOCALAPPDATA%\Llamacpp-Model-Launcher\control-token.txt` (rewritten at every launcher start; `Swap-Model.ps1` does this for you). Browser requests are refused. `GET /status` needs no token.
*   `POST /reload {"entry": "<name>", "force": false}` — restart an entry **only if its config JSON actually changed on disk**; unchanged returns `changed:false` and touches nothing, changed returns a structured `diff`. This is how an agent edits a Strata config and makes the running engine pick it up with one command:

```powershell
& 'D:\dsh\DSH_Improvements\model-orchestrator\Swap-Model.ps1' -Action Reload -Entry 'Strata-Qwen3-IQ3_S'
```

Full agent contract, ownership rules and troubleshooting: [`docs/AGENT_RELOAD_HOWTO.md`](docs/AGENT_RELOAD_HOWTO.md).

##   Change Log

*   12/22/2026 - fixes from a full review: crashes, failed swaps, lost edits, and flags that llama.cpp removed.
    *   **Fix: the launcher did not start when the models file was missing** - the "Models File Not Found" dialog itself crashed. Browse and Cancel now work.
    *   **Fix: a swap through `/start` could fail and leave no model running** - the new engine was started before the old one's exit was registered. The launcher now waits for the exit, as `/reload` does.
    *   **Fix: Discard or Reset could undo changes made to a Strata JSON outside the launcher** - the launcher now only takes back its own unsaved launch write. Reset shows the file as it is on disk.
    *   **Fix: `/reload` with unsaved edits, or before anything was loaded** - unsaved edits are now refused with an error (same rule as `/start`) instead of opening a dialog; a reload on a fresh launcher starts the entry.
    *   **Fix: an unexpected error closed the launcher without a message** - errors are now shown and written to `launcher-errors.log` in `%LOCALAPPDATA%\Llamacpp-Model-Launcher\`.
    *   **Fix: Cancel on Add or Duplicate did not cancel** - Add now offers Save / Discard / Cancel. Duplicate offers Save / No (keep the changes only in the copy) / Cancel, and copies the environment variables shown in the editor.
    *   **Fix: deleting or saving a profile could leave `env:` / `llamacppdir:` lines behind** - when a blank line came before them, they ended up on the profile above.
    *   **Fix: a whole number in a Strata config became text when changed to a decimal** - `1` to `0.7` now saves `0.7`, not `"0.7"`.
    *   **Fix: `/status` said `loaded` while llama-server was still loading** - it now waits for the load to finish.
    *   **Flags for current llama.cpp builds (checked against b12675)** - `--no-mmap` / `--mlock` are replaced by `--load-mode` in the parameter browser, the tuning wizard, the first-run template and the example files. Flags that no longer exist were removed from the browser, and `--draft` / `--draft-min` became `--spec-draft-n-max` / `--spec-draft-n-min`. Older builds still need the old flags; type them in by hand. Existing models files are not changed.
    *   Release EXE is `run_app.exe` (rebuilt in `dist\`)
*   12/09/2026 - low-severity fixes from the same audit (output panel, log decoding, waits, process kills).
    *   **Fix: tags vanished from the output panel** — log lines were added as rich text, so `<think>`, `<tool_call>`, `<|im_start|>` and similar template tags in engine logs disappeared or broke the formatting. The panel now shows every line as plain text, exactly as the engine printed it.
    *   **Fix: accented and non-Latin characters could drop out of the log** — a character split across two reads of the engine's output was thrown away. Output is now decoded continuously, so it arrives intact.
    *   **Fix: the window froze during long waits** — the Strata full stop (up to 20 s) and freeing a port for a swap (up to 30 s) slept in 0.5–2 s steps. They now wait in short steps and keep the window responsive; the time limits are unchanged.
    *   **Fix: a stop could hit an unrelated process that reused a PID** — the launcher now notes each process's start time when it decides to stop it and skips the kill if that PID has since been taken by another process.
    *   **Fix: greedy Strata config regenerated by the wrong script** — when no `make-greedy-config*.py` mentioned the missing greedy file, the only script in the folder was run anyway, even if it builds a different config. The launch now stops with a clear message instead.
    *   **Fix: a new profile could silently duplicate an existing name** — saving a new profile called `X` when the file already has `X` twice (shown as `X - Config 1/2`) added a third `X`. That name is now refused.
    *   Process helper commands (`taskkill`, `netstat`) now run without a shell. `Others/` and debug zips/logs are ignored by git.
    *   Release EXE is `run_app.exe` (rebuilt in `dist\`)
*   12/09/2026 - medium-severity fixes from the same audit (profiles, Strata config editor, config.ini, process handling).
    *   **Fix: profile names containing `/` or `\` were glued to the previous profile** — a name like `unsloth/Qwen3-8B` looked like a command line, so it became "Config 2" of the profile above it. It now loads as its own profile.
    *   **Fix: negative numbers and extra values in commands** — `--seed -1` showed `-1` as a separate flag, and extra values such as the `0.5` in `--lora-scaled x.gguf 0.5` were dropped on save. Negative numbers are now values, and extra values are kept (shown as "(extra value)" in the editor).
    *   **Fix: the Strata config editor saved objects and nulls as text** — nested objects and `null` were written back as strings like `"{'a': 1}"` or `"None"`. They are now shown and saved as JSON, and invalid JSON refuses the save instead of writing a string. A `null`/object value must now be typed as valid JSON (a plain word in quotes, e.g. `"word"`).
    *   **Fix: changing paths wiped other `config.ini` settings** — saving the Llama.cpp directory or models file rewrote `config.ini` with only `[Paths]`, deleting the `[Control]` port. Only `[Paths]` is updated now, a `%` in a path no longer causes an error, and `config.ini` is written as UTF-8.
    *   **Fix: which `config.ini` was read depended on the working folder** — the path is now resolved once at startup (the working folder's `config.ini` if it exists, as before, else the one next to the EXE) and logged as `[CONFIG] using ...`.
    *   **Fix: Strata stop could kill unrelated processes** — it ran `taskkill /IM strata.exe` for the whole PC and killed any Python or unknown process holding the port. It now records the processes the launcher started and kills only those (or a `strata.exe` / `strata-vision.exe` on its own port); anything else is reported, not killed.
    *   **Fix: macOS/Linux stop left child processes running** — unloading now stops the whole process tree (SIGTERM, then SIGKILL after 5 s). Untested on macOS/Linux.
    *   Release EXE is `run_app.exe` (rebuilt in `dist\`)
*   12/09/2026 - security audit of the local control endpoint (port 8765).
    *   **Fix: web pages could drive the control endpoint** — a page open in the browser could send a no-CORS `POST /stop`, `/reload` or `/start` to `127.0.0.1:8765`. Every `POST` now needs the per-run token (`X-Launcher-Token`, file in `%LOCALAPPDATA%\Llamacpp-Model-Launcher\`), `Content-Type: application/json`, and requests with an `Origin` header are refused.
    *   **Fix: `/start` with a port could kill any process** — freeing the port force-killed whatever listened on it. It now only stops model engines (executables from the models file, llama-server, ninfer-serve, strata, python) and refuses the swap otherwise. Ports must be 0 or 1024-65535.
    *   **Fix: control answers could go to the wrong caller** — answers were matched to requests in arrival order, so a `/status` during a reload got the reload's answer (and vice versa), and one timeout shifted every later answer. Each request now carries an id; start/stop/reload are serialized; a refused second reload no longer clears the running reload's busy flag.
    *   **Fix: `/status` reported the wrong port for a model started on a control-chosen port** — it showed the editor's `--port` (default 8080) and stayed "loading", so `Swap-Model.ps1 -Action Reload` waited out its timeout and reported `loaded=False`. `/status` now reports the port the engine was actually launched on.
    *   `Swap-Model.ps1` sends the token automatically and now reports the launcher's own error text on a refused call.
    *   Release EXE is `run_app.exe` (rebuilt in `dist\`)
*   12/09/2026 - while tuning the Qwen4 35B ATX profile I added a second env var (`LLAMA_PLE_RESIDENT=1`) and the engine never saw it; the launcher was only passing the first one.
    *   **Fix: profiles with more than one `env:` line now get all of them** — only the first `env:` line of a profile reached the engine; every additional variable was silently dropped.
        *   Root cause: `load_models()` kept just the first `env:` line of each block. Env lines are now grouped per profile (and per occurrence for duplicate names) and all applied, one `KEY=value` per line in the Environment Variables box.
    *   **Fix: saving a profile with several env vars corrupted the models file** — `save_model()` wrote the whole box as a single `env:` line, so every variable after the first landed on a line without the `env:` prefix. New and edited profiles now get one `env:` line per variable, and editing replaces the profile's whole env group (it no longer looks only 3 lines past the command).
    *   Release EXE is `run_app.exe` (rebuilt in `dist\`)

    > 🤖 All changes implemented by Claude Code with Claude Opus 5.5

*   12/07/2026 - so in deepseek harness, I was tuning the new qwe4n 35b model but the launcher lacks the ability to restart and reload a profile that had been changed(from tuning..etc) so it asked me to do it myself(restart+reload) so I had this feature added so the harness can do it automatically.
    *   **Reload a model after editing its config** — `POST /reload` on the control endpoint restarts a loaded entry *only when its config file actually changed on disk* (fingerprinted at load time); unchanged → nothing is restarted, changed → stop + relaunch on the same port plus a structured `diff` of what moved. `Swap-Model.ps1 -Action Reload` wraps it in one command (resolve entry from the live port → reload → wait → verify the canonical id), no elevation and no scheduled task.
        *   The editor panel is refreshed from the file before relaunching, so the provisional launch write can never clobber the on-disk edit.
        *   `Status` now cross-checks the launcher's live `/status` instead of trusting a stale `swap-log.tsv` row, and prints `PROV-MISMATCH` when they disagree.
*   12/03/2026 - So I wanted my harness to able to swap models(deepseek->qwen fn -> deepseek..etc) so I had the following added.
    *   **Local control endpoint — model swaps through the launcher** — the launcher now listens on `http://127.0.0.1:8765` so `Swap-Model.ps1` (and other local tools) can drive start/stop *inside* the launcher: the engine stays a child of the launcher and the GUI shows the real load log, status colour and tokens/s instead of a detached cmd window.
        *   `POST /start {"entry": "<profile>", "port": <port>}` selects the profile, frees the port and loads it; `port` rewrites `--port` for this launch only, the saved entry is untouched. `POST /stop` runs the launcher's full stop. `GET /status` / `GET /entries` report status, loaded entry, port, PID and the profile list.
        *   **Web UI stays off for swaps** — `Enable Web UI` / `Auto-Open Web UI` now default off and are persisted (`ui_options.json`); a control-driven load forces `--no-webui` (llama.cpp), strips `--open` (Strata) and never opens a browser.
        *   Loopback-only with a Host-header rebinding guard; a taken port fails open — the launcher still starts, the endpoint just logs it.
        *   Hardened: a second launcher instance can no longer hijack or break the running instance's control port, and control-driven loads never pop modal dialogs (they log and return the reason instead), so an unattended swap cannot hang.

*   10/18/2026 -
    *  **Reasons** — so I have upgraded my ram to 128gb and able to play around with Qwen 3.8 Flash next model, particularly using Strata running Qwen3.8-Flash-Next-GSQ-RCO-IQ3_S from ISTA-DASLab. So I figure why not add this to this launcher so I can see all the config/parameters from the json file. I managed to run it fine on my system, window 10. as for other os, I am not able to test. You can copy my own models txt file, particularly the strata profiles(greedy and non greedy) and manipulate it from there to start if ya want.
    *   **Strata inference engine support** — full integration of the Strata engine (`serve/server.py` wrapper + `strata.exe`) alongside Llama.cpp and NInfer, with two example profiles (`Strata-Qwen3-IQ3_S` and `Strata-Qwen3-IQ3_S-Greedy`) in the default template
        *   Launches the venv Python + `serve\server.py --engine strata --config <json> --port 8081` directly — no .bat files, no UAC prompt; 2 MB large pages are enabled per launch after a one-time elevated run of the new `grant-large-pages.ps1` (+ log off/on); falls back to 4 KB pages with a log warning until then
        *   **Strata Config (JSON) editor** — a new section under the parameter editor mirrors the profile's own config file exactly as editable rows: **Engine Args** (the `strata.exe` flags inside the JSON), **Sampling**, **Config Settings**, **Vision**, **Engine Environment** — with add/remove per row and type-preserving save
        *   **Save to File** writes the JSON config (validated, previous version kept as `<name>.json.bak`) *and* the models.txt plumbing; if the JSON write fails, nothing is saved
        *   **Unsaved config edits are live at launch** — clicking Load first writes the editor state to the JSON file (with `.bak` backup), so the engine starts with exactly what the launcher shows (same contract as llama.cpp profiles); that write is *provisional* — **Reset** and **Discard** (switching profiles / exiting) revert the file to the state from when the profile was selected or last saved, so unsaved edits never survive on disk
        *   **Multiple Strata model families can share one folder** — when a greedy config is missing, the launcher runs the `make-greedy-config*.py` script that actually generates *that* greedy file (matched by name), so e.g. IQ3_S and UD-Q4_K_XL greedy profiles in the same folder never regenerate each other's configs
        *   Greedy config is regenerated from the live one via `make-greedy-config.py` **only when missing** — direct edits to any config file are never overwritten
        *   Port conflict guard refuses to launch Strata on a busy port; the wrapper's `ready:` line triggers LOADED + Auto-Open of the Strata web app
        *   **Stop = full STOP-STRATA.bat replication** — wrapper tree killed first, then `strata.exe`/`strata-vision.exe` sweep, then the port is polled free (up to 20 s) so no auto-restart survivors remain
        *   Dedicated Strata parameter browser: `serve/server.py` flags plus five click-to-add groups of `strata.exe` engine flags (Context & KV, Model & PLE, Speculative/MTP, Expert Cache/Adaptive, Prefill/Cache/GPU) that land in the config's args section
        *   Tuning Wizard blocked for Strata (tuning lives in the JSON config); `--no-webui` never injected
    *   **Fixes & improvements**
        *   **Llama.cpp / NInfer profiles load again** — the Strata release switched to direct process launches, which cannot resolve a bare executable name (`llama-server.exe`) from the server directory: loads silently produced no output and stuck on **Loading...** forever. The executable is now resolved from the profile's server directory first (then `PATH`), and any failed launch shows `[ERROR] Failed to start process: …` with an **Error** status instead of hanging silently
        *   **Unquoted model paths with spaces** in the models file are now merged back into one path (e.g. `-m D:\backup models\Qwen.gguf`)
        *   **Duplicate-name profiles keep their own `env:`/`llamacppdir:` blocks** — command lines are recognized structurally, so identical commands no longer steal each other's metadata
        *   **GPU names containing commas** no longer break the `nvidia-smi` fallback detection (memory columns were shifted)
        *   **Tuning Wizard** now honors your **Min VRAM (MB)** floor everywhere (was hardcoded 600 MB in the context search), fallback strategies keep your target-context choice, and the per-level retry loop was cut 20→5 rounds (the inner `-ts` balancing already retries 50×) to stop hours-long thrash
        *   **Web UI checkboxes** are restored after the Tuning Wizard finishes; `stateChanged` → `toggled(bool)` signal wiring (stable across Qt builds); removed a broken `check.png` style reference
        *   **Output log is bounded** (~200 K chars, trimmed on line boundaries) so long server runs stay fast
    *   Release EXE is `run_app.exe` (rebuilt in `dist\`)
	*	Note: the example for strata is my own which I have ngram to ram because I have enough ram to do so. If you do not, make sure to change it so it load to ssd. Though by loading your json, it should load all your current config. Also, Strata default is greedy sampling, I just created 		a non grredy just to have the recommended sampling settings from qwen.

    > 🤖 All changes implemented by Deekseek Harness with Qwen3.8-Flash-Next IQ3_S (running Strata on this launcher)

*   08/18/2026 -
    *   **Critical fix: deleting a profile wiped the env vars of other profiles** — after deleting any profile, most of the *other* profiles lost their environment variables and had to be re-added/saved manually.
        *   Root cause: `delete_model()` kept a `found` flag true for the rest of the file and skipped **every** `env:`/`llamacppdir:` line appearing after the deleted profile — including the ones belonging to unrelated profiles below it
        *   Fix: delete only the target model's own block (name line + command line + the env/dir lines immediately following that command); nothing else in the file is touched
    *   **NInfer: Image Max Tokens parameter** — the NInfer parameter editor gained a **Vision Parameters** section with `--image-max-tokens`. Once you upgrade to a NInfer build that supports the flag (0.6.2), set it to cap vision tokens per image so large screenshots are downscaled server-side (like llama.cpp) instead of tripping the attention-pairs budget with a 413. Recommended: 1024. The current 0.6.1 binary rejects the flag, so don't add it until the new binary is in place
    *   Release EXE is `run_app_v055.exe` (versioned name so the running `run_app.exe` could keep working during the upgrade)

    > 🤖 All changes implemented by [pi](https://pi.dev) with Qwen 3.8 27B Q5 K XL

*   08/16/2026 -
    *   **Critical fix: per-model Environment Variables lost on save** — typed an env var (e.g. `MTMD_BACKEND_DEVICE=cuda1`), saved, exited, and it was gone on reopen. Affected every profile.
        *   Root cause: `save_model()` located the write position for the `env:` line with `lines.index(new_command)`, which finds the *first* matching command in the file. Whenever two profiles shared an identical command (what happens after **Duplicate** + rename), the env line was written into the *other* profile's block and yours never received it.
        *   Fix: use the index of the model block that was actually found instead of re-searching the file
    *   **Environment variables now work on all platforms** — previously injected via raw `set KEY=value` lines in a temp `.bat` file (Windows-only, and unsanitized user text = command-injection risk). Now applied via `QProcessEnvironment` on both platforms, with a validator that rejects lines whose key is not a valid env variable identifier
    *   **Tuning Wizard benchmarks the right server** — the wizard's API requests were hardcoded to `127.0.0.1:8080`; now reads the model's actual `--host`/`--port` from its command
    *   **More robust parameter row reading** — `get_parameters()` no longer assumes the input widget is at layout index 0; input widgets are tagged with an `is_param_input` property instead

    > 🤖 All changes implemented by [pi](https://pi.dev) with Qwen 3.8 27B Q5 K XL

*   07/28/2026 -
    *   **NInfer inference engine support** — full integration of `ninfer-serve.exe` alongside Llama.cpp models
        *   Dual-engine support: recognizes both `llama-server.exe` and `ninfer-serve.exe` as valid executables
        *   Positional model path for NInfer (no `-m` flag) — correctly handled in parse/build round-trips
        *   Dedicated NInfer parameter set (5 groups: File Paths, Server, Context & Memory, Threading & GPU, Logging)
        *   Parameter browser auto-switches between Llama.cpp and NInfer parameter sets per model
        *   Tuning Wizard blocked for NInfer models with informative message
        *   `--no-webui` auto-append excluded for NInfer (Llama.cpp-only flag)
        *   Browse button for NInfer model paths with `.ninfer` file filter
        *   Default template includes NInfer example entry
    *   **Bug fixes**
        *   `-m` flag leaking into NInfer commands — fixed `get_parameters()` to use stored original key
        *   `UnboundLocalError` on model switch — moved `import os` to top of `_is_file_path()`
        *   `--no-webui` appended to NInfer commands — now checks engine type before modifying
        *   `delete_model` now properly removes associated `env:` and `llamacppdir:` lines

    *   **NInfer engine references**: https://github.com/Don-Chad/ninfer-3090 · https://github.com/Neroued/ninfer

    > 🤖 All changes implemented by [pi](https://pi.dev) with Qwen 3.6 27B

*   07/18/2026 -
    *   **Auto Browse buttons for path parameters** — parameters with file or directory paths now automatically get a **Browse...** button
        *   Detects Windows paths (`D:\path\to\file`), Unix paths (`/usr/local/bin`), and relative paths with known extensions
        *   Context-aware file filters (GGUF, JSON, TXT, YAML, etc.) based on file extension
        *   Non-path parameters remain clean — no unnecessary buttons
    *   **Configurable safe resource overhead in Tuning Assistant** — safety margins are now user-adjustable instead of hardcoded
        *   New **Min VRAM (MB)** input (default: `600`) — minimum VRAM kept free during tuning
        *   New **Min RAM (MB)** input (default: `1024`) — minimum RAM kept free during tuning
        *   Inputs toggle on/off with the **"Ensure Safe Resource Overhead"** checkbox under *Additional Optimization*
        *   Allows power users to tighten or relax safety floors based on their system

    > 🤖 All changes implemented by [pi](https://pi.dev) with Qwen 3.6 27B

*   07/14/2026 -
    *   **Per-model Llama.cpp directory override** — associate a specific llama.cpp build (CUDA, Vulkan, etc.) with each model, so switching models automatically uses the right build without manual directory changes
        *   New `llamacppdir:` line in `models.txt` (same pattern as `env:`)
        *   New "Llama.cpp Directory" field in the Right Panel with **Browse...** and **× clear** buttons
        *   Falls back to global directory from `config.ini` if not set per-model
        *   Carried over on duplicate, cleared on new model
    *   **First-run welcome dialog** — on startup with no models file configured, the app offers:
        *   **[Create Template]** — auto-creates a ready-to-edit `models.txt` in your Documents folder with real-world examples (including `llamacppdir:` and `env:` usage)
        *   **[Browse...]** — pick your own existing models file
        *   If template already exists: offers **Open Existing** / **Overwrite** / **Browse**
    *   **Missing file detection** — if the configured models file is deleted/moved, the app prompts to browse to it on startup
    *   **Config API improvements** — added `get_config()` and `set_config()` methods for individual key access
    *   **Path labels update on startup** — "Models File" label now correctly reflects the resolved path after template creation
    
    > 🤖 All changes implemented by [pi](https://pi.dev) with Qwen 3.6 27B

*   07/11/2026 -
    *   **Added optional Environment Variables field** — discovered I can load the 27B model on my 3090 and offload mmproj to my 2070 instead of CPU for some boost reading image. optional.
    
    > 🤖 Created/pushed with pi + Qwen 3.6 27B UD Q5K XL

*   07/07/2026 -
    *   **llama.cpp b9870 compatibility — Tuning Wizard log parsing fix**:
        *   **Root cause**: llama.cpp build 9870 hides critical model metadata (layer count, context length, GPU info, KV cache stats) at default verbosity (`-lv 3`). Trace verbosity (`-lv 4`) is now required.
        *   **`tuning_wizard.py`**: Added `-lv 4` flag to Phase 1 (metadata extraction) and Phase 2 (KV cache probe) parameter sets.
        *   **`main_window.py` — `cuda_device_regex` rewrite**: Old format `Device 0: NVIDIA GeForce RTX 3090,` → New format `CUDA0   : NVIDIA GeForce RTX 3090 (24575 MiB, ...)`. Regex updated with backward compatibility for older builds.
        *   **`main_window.py` — New `kv_memory_table_regex`**: The old `llama_kv_cache: size = X MiB (Y cells)` line was removed in b9870. Added fallback parser for the new `| memory breakdown [MiB] |` table, extracting context (KV cache) MiB per GPU. MB/token derived from `context_mib / (n_ctx_slot × n_slots)`.
        *   **`main_window.py` — `n_expert` regex fix**: Adjusted `\s+` → `\s*` to handle extra whitespace in `print_info: n_expert              = 32`.
        *   **`main_window.py` — GPU parsing loop**: Updated to handle both old (2 capture groups) and new (3 capture groups) CUDA device regex formats.
        *   **`main_window.py` — KV cache `handle_stdout`**: New section "1b" parses memory table rows as fallback when old-format KV line is absent.
        *   **`command_builder.py`**: Custom `_parse_args()` replaces `shlex.split()` to avoid backslash mangling on Windows (preserves paths and JSON values).
    *   **Windows path handling fix**: `shlex.split` now uses non-POSIX mode on Windows to properly preserve backslashes in file paths
    *   **f-string backslash fix**: Extracted Windows example paths into dedicated variables (avoids backslash escaping issues in f-strings on Python < 3.12)
    *   **Chat template file browser**: Added "Browse..." button for `--chat-template-file` parameter with Jinja/text file filter
    *   **Refactored `_browse_file`**: Now accepts custom file type filters for flexible reuse
    *   **Added `.idea/` to `.gitignore`** (PyCharm IDE config)
    *   **Initialized `CHANGELOG.md`**
    
    > 🤖 All changes implemented by [pi](https://pi.dev) with Qwen 3.6 27B

*   04/03/2026 - 
    * ## Merged PR from NeshaLe for Add macOS Apple Silicon support, summary below, Thank You NeshaLe: 

		* Adds full macOS Apple Silicon support while keeping all Windows code paths untouched.

		* **Cross-platform process lifecycle**: Direct QProcess launch on macOS (no .bat files), SIGKILL for unload
		* **Apple Silicon GPU detection**: Detects Metal GPU via sysctl, reports unified memory as VRAM
		* **Cross-platform command building**: POSIX shlex parsing and `shlex.join()` on macOS
		* **Platform utilities module**: Centralized `IS_WINDOWS`/`IS_MACOS` checks, `get_executable_name()`, `kill_process_tree()`
		* **Model file parsing**: Accepts both `llama-server` and `llama-server.exe`
		* **Tuning wizard**: Skips CUDA device pinning on macOS, Metal OOM detection
		* **Help docs**: Updated with Apple Silicon guidance (unified memory, mmap, setup instructions)
		* **QoL fixes**: Button state fix for macOS, font fix (Menlo), SyntaxWarning fix, `config.ini.example` with auto-copy on first launch

	## Tested on
	* Apple M4 Max, 128GB unified memory
	* llama.cpp installed via Homebrew (`brew install llama.cpp`)
	* Qwen3.5-27B and Qwen3.5-35B models with 262K context
	* Load, unload, vision (--mmproj), and web UI all working
	
	> As you mentioned in your Reddit post: "if you clone the repository and throw it in Gemini or similar sota, you can easily get it to work with Mac" — that's exactly what we did here. Great app, thanks for building it!
	
	🤖 Generated with [Claude Code](https://claude.com/claude-code)


*   01/01/2026 - 
    *  Due to recent changes to llamacpp, the following parameters are added as default: 
		*  -np 1(this refer to concurrent parallelism, before it was default 1 now 4 which seem to require more vram/ram, turn this off if you require multiple concurrent chats)
		*  -fit off(this is a new feature that auto configure llm, seem not quite as good as manual tuning atm)
		*  -cd 4096(draft context, used to be 4096, now 0 which is the model max context which takes more vram, only required if draft model is present)
		*  refer to https://github.com/ggml-org/llama.cpp/issues/18258 to why thee changes are made
*   12/21/2025 - 
    *  llamacpp build b7410 introduced -fit parameter. This default to be on and have noticed it cause major slowdown/OOM on previous working models. If you must use later llamacpp builds, add -fit off if you run into these issues. I will update this as needed. check https://github.com/ggml-org/llama.cpp/issues/18258 for further progress.
*   12/18/2025 - 
    *   Attempts to remove unnecessary test runs.
	*	Added stability test to pahe 4.6 for more acurate reading
*   12/13/2025 - 
    *   prediction on amount of layers to offload tp ram is a bit smarter as well as predicting ctx cost.
*   12/10/2025 - 
    *   Safety Guard is only enable if Ensure Safe Overhead is checked in tuning assistant. Ensure Safe Overhead is checked by default, if unchecked on model that > RAM+VRAM, prepare for disk paging...
	*	updated help documentation
*   12/05/2025 - 
    *   Moved diagnostic log to the main tuning window
	*	fixed browse button
	*	qwen3 vision dense model can only have draft or vision, not both, popup added for user to choose if they added both.
*   12/03/2025 - 
    *   Added new option to Tuning Assistant window:
		*	Ensure Safe System Overhead:
			*	checked by default
			*	will check on best configuration found whether system reources(VRAM or RAM) are dangerously close to limit, if so will reduced desired/best context down accordingly
			*	ensure there are at least 600MB of vram or 1GB of RAM avai
			*	added this feature because the current tuning process will squeeze every last drop of your gpu vram and sometime it will OOM if you pass a very long input context or interact with model for a long time.
*   12/01/2025 - 
    *   significant changes to offload to cpu strategy, minor changes to the other 2 strategies
    *   user has option to enter desired context in Tuning Assistant window, whether it will me met is another question. Auto is set to max or achievable context.
*   11/20/2025 - 
    *   added --mmproj parameter popup for qwen3 VL model during the initial starting of tuning
    *   minor refactoring, trying to make main_window.py smaller
    *   minor bug fix to command window not trigger dirty flag
*   11/18/2025 - 
    *   Add recommendation for tuning strategy
    *   A way to cancel the tuning process
*   11/17/2025 - 
    *   New ui for Tuning Model, display system and model info alongside of Tuning Configuration and recommended parameters
    *   Tuning process now auto adjust context value alongside with tensor split and layer offload.
    *   User has a choice to offload stragety(Single gpu only, multi gpu(vram only), or multi-gpu + cpu offload)
    *   User also has option to maximize context size after offload. Which if you have left over vram, it will fill them with context up to max context. This option will work with single and multi gpu.   	*      I'm currently testing multi-gpu+cpu offload but there some issues..


##   Limitations and Scope
<details>
<summary><strong>🖥️ Known Limitations and Scope</strong></summary>

The Llama.cpp Model Launcher is a powerful tool designed to automate and simplify the process of finding optimal settings for your models. However, like any software, it has boundaries and design considerations. Please review these known limitations to understand the wizard's current behavior and whether it's the right fit for your specific hardware and goals.

#### **1. Understanding the "CPU Offload" Strategies**

This is the most important nuance in the wizard's current logic. You might select a "with CPU Offload" strategy with the goal of maximizing your context window by using system RAM, even at the cost of speed.

However, the wizard's primary goal is **always to maximize performance (tokens/second) first.**

Here’s how it works:
1.  The wizard first finds the absolute maximum number of model layers (`-ngl`) that can fit into your GPU VRAM while remaining stable.
2.  It then takes that configuration and finds the largest context size (`-c`) that can fit within that **VRAM-only limit.**

**What this means for you:** If your model and a basic context window can fit entirely into your GPU's VRAM, the wizard **will not** intentionally offload layers to the CPU to enable an even larger context size. It prioritizes the speed gain from keeping everything in VRAM.

*   **Example:** You have a 30B model and a GPU with enough VRAM to hold all of its layers. You select the "Multi-GPU with CPU Offload" strategy, hoping to get a 128k context. The wizard will instead determine that a full GPU offload is possible and will find the maximum context that fits in VRAM (e.g., 32k), ignoring the CPU offload part of your request because it wasn't needed for the initial load.

This is a deliberate design choice to favor speed, but we recognize that some users prioritize context length above all else. Future versions may include a dedicated "Context First" tuning mode.

#### **2. Platform Support**

*   **Windows + NVIDIA**: Full support with CUDA GPU detection, `.bat` process execution, and `taskkill` process management.
*   **macOS Apple Silicon**: Full support with Metal GPU detection, unified memory reporting, and direct process management. Tested on M4 Max with 128GB unified memory.
*   **macOS Intel / Linux**: Not tested. The app may work but GPU detection will be limited.

#### **3. GPU Support**

*   **Windows**: NVIDIA GPUs only (via `pynvml` / `nvidia-smi`). AMD and Intel GPUs are not supported.
*   **macOS**: Apple Silicon Metal GPU with unified memory. The app reports system RAM as GPU memory since they share the same pool. Multi-GPU strategies do not apply — Apple Silicon has a single GPU.

#### **4. Hardware Testing Scope**

*   **Primary Testbed:** The majority of testing was performed on a system with a **dual NVIDIA GPU setup**.
*   **Single GPU:** The "Single GPU" strategies are considered stable and are expected to work reliably.
*   **3+ GPUs:** Configurations with three or more GPUs have not been tested and may produce unexpected results with the tensor split (`-ts`) logic.

#### **5. Limited Testing on Very Large Models (>70B)**

The development and testing system is equipped with **32 GB of DDR4 RAM**. This is sufficient for tuning models up to the 70B class, which often require partial CPU offloading. However, extremely large models (>100B) that would be almost entirely reliant on system RAM have not been thoroughly validated. The wizard's dynamic timeouts and memory calculations may not be perfectly calibrated for the performance characteristics of these huge models.
Some large models technically will able to run if manually configured which the wizard will fail on auto tune due to the back of system resources.
Currently the wizard does not take into consideration of hard disk paging as an option to load model so if the wizard find itself running out of RAM, it will abort the tuning.
Current safety guard is 1GB RAM and 0.6 VRAM. Abort/Stop if < 1GB RAM, shave context if < 0.6GB VRAM

#### **6. Agressive context tuning **

Currently the context tuning is super aggressive, it will squeeze all your vram for the most context. The app is sending a ~2k token for stability test so if you and sending very large context to the llm, you WILL see it running out of memory. In this case you need to either manually lower the context to compensate for this or use your own stability long prompt(located in the parameters_db.py -> BENCHMARK_PROMPT, just use your super lomg prompt here so the model can adjust tuning context properly to your long prompt).
Updated- Added overhead feature in tunung assistant ui



</details>

  

