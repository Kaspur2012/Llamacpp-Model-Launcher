# Launcher control endpoint & `Reload` — agent howto

**Audience:** any agent in any workspace that edits a model config and then needs the
*running* engine to pick the edit up without the owner clicking anything.

**Prerequisite:** the Llamacpp Model Launcher is running (it owns the engine and the
loopback control endpoint). Check: `Invoke-RestMethod http://127.0.0.1:8765/status`.
Nothing else is needed — no elevation, no scheduled task, no sandbox escape.

---

## 1. The one command

```powershell
& 'D:\dsh\DSH_Improvements\model-orchestrator\Swap-Model.ps1' -Action Reload -Entry '<exact launcher entry name>'
```

That is the whole workflow. It:

1. asks the launcher which entry is loaded (or uses `-Entry`),
2. calls `POST /reload` (the launcher re-reads the entry's JSON config **from disk**),
3. restarts the engine **only if the file actually changed** (unchanged → no restart, ~1 s),
4. waits for readiness and chat-probes the canonical id (`local-model`) so the session is
   proven to land on the reloaded engine.

Add `-Force` to restart even when the config is byte-identical. Add `-Entry <name>` when
nothing is loaded or when the live port is ambiguous.

Exit text: `RELOAD  <entry>  config unchanged on disk - engine NOT restarted (pass -Force…)`
means the no-op path ran (this is success, not failure). `RELOAD OK … restarted` lists the
changed keys (`changed=args,port,…`).

## 2. Raw HTTP contract (what the script wraps)

Base: `http://127.0.0.1:8765` (loopback only, Host-header guarded). JSON in/out.

**Auth (2026-12-09 build onward):** every `POST` needs the header `X-Launcher-Token: <token>` and `Content-Type: application/json`. The launcher writes a new token at each start to `%LOCALAPPDATA%\Llamacpp-Model-Launcher\control-token.txt` (macOS/Linux: `~/.config/llamacpp-model-launcher/control-token.txt`, mode 0600). `GET /status` and `GET /entries` need no token. Any request with an `Origin` header (i.e. from a browser) is refused with 403. `POST /start` only frees a port held by a model engine (an executable from the models file, llama-server, ninfer-serve, strata, python); anything else on the port is left running and the swap is refused. Ports must be 0 or 1024-65535.

```powershell
$t = (Get-Content "$env:LOCALAPPDATA\Llamacpp-Model-Launcher\control-token.txt" -Raw).Trim()
Invoke-RestMethod http://127.0.0.1:8765/reload -Method Post -Headers @{ 'X-Launcher-Token' = $t } `
    -ContentType 'application/json' -Body '{"entry":"Strata-Qwen3-IQ3_S"}'
```

| Route | Body | Purpose |
|---|---|---|
| `POST /reload` | `{"entry": "<name>", "force": false, "port": 0}` | restart the loaded (or named) entry iff its config changed on disk; `port` overrides the relaunch port (0 = the port it was loaded on) |
| `GET /status` | — | `{"ok", "status": "loaded"|"loading"|"unloaded", "entry", "port", "pid"}` |
| `GET /entries` | — | every profile name in the models file |
| `POST /start` | `{"entry": "<name>", "port": 8081}` | full swap: stop incumbent, free the port, load; web UI forced off |
| `POST /stop` | — | the launcher's normal Stop (full Strata stop) |

`POST /reload` responses:

```json
{"ok": true,  "restarted": false, "changed": false, "entry": "Strata-X", "port": 8081,
 "message": "config on disk is unchanged - nothing restarted"}

{"ok": true,  "restarted": true,  "changed": true,  "entry": "Strata-X", "port": 8081,
 "diff": {"args": {"added": ["--adapt-min-gain", "2.0"], "removed": ["--vision"]},
          "port": {"old": 8081, "new": 8082}}}

{"ok": false, "error": "the engine did not start - read the launcher's output panel"}
```

`diff` is informational: top-level JSON keys that moved (`old`/`new`), plus `args`
`added`/`removed` (multiset-aware) or `reordered`, or an `old`/`new` pair when `args`
changed type. HTTP `409` = a reload is already in flight; `400` = bad `port`.

## 3. What reload does and does not do

- **Does** compare `sha256` of the entry's `--config` file (fingerprinted at load time)
  against the file now. Unchanged → *nothing is touched* (no 25–60 s stall). Changed →
  stop, relaunch on the same port, re-baseline the fingerprint.
- **Does** refresh the launcher's JSON editor panel from disk before relaunching, so the
  provisional launch write can never overwrite the agent's edit.
- **Refuses** (`ok: false`, nothing stopped) when the launcher's editor has unsaved changes:
  save or reset them in the launcher first. `/start` has the same rule.
- **Does not** re-read the models file: it is only about the entry's `--config` JSON.
  llama.cpp entries have no config file, so they only reload with `-Force`.
- **Does not** change the saved entry (`--port` overrides apply to that launch only).

## 4. Ownership rules (do not break the session)

- The engine on the session port (`:8081`) is protected: use `-Action Reload`, never a raw
  `POST /stop` + `POST /start` against it while the owner's session is live.
- Do **not** `taskkill` the launcher while it owns the engine: closing it unloads the model
  and drops every session on that port. Use the launcher's Stop (or `-Action Reload`).
- A launcher-owned engine can only be stopped by the launcher. Keep the whole life of a
  swap inside `-ViaLauncher` (Route) or `-Action Reload`.
- After a non-router load (GUI/manual), `Status` may print `PROV-MISMATCH … trusting the
  launcher` — that line is the fix working, not an error.

## 5. When the launcher is not reachable

`Reload` fails fast with the exact fallback named in the error:

```powershell
& 'D:\dsh\DSH_Improvements\model-orchestrator\Swap-Model.ps1' -Action SelfSwap -Entry '<name>' -ViaHelper
```

(needs the elevated `DSH-ModelSwap` task, registered once via `Register-SwapHelper.ps1`;
from a default sandbox that task may itself be unreachable — start the launcher instead,
it is the sandbox-free path).

`/reload` returning `404` means the **old launcher build** is running (the endpoint was
added in v0.56); replace the exe (`dist\run_app.exe`) and relaunch.

## 6. Minimal end-to-end example

```powershell
# 1) edit the JSON (file write; the engine already read the old content)
$cfg = 'D:\llamacpp\strata-qwen-iq3s-m6b2\strata-iq3_s.json'
(Get-Content $cfg -Raw).Replace('"512000"','"262144"') | Set-Content $cfg -NoNewline

# 2) one command: re-read + restart iff changed, session port kept
& 'D:\dsh\DSH_Improvements\model-orchestrator\Swap-Model.ps1' -Action Reload -Entry 'Strata-Qwen3-IQ3_S'

# 3) confirm (read-only)
Invoke-RestMethod http://127.0.0.1:8765/status | Format-List
Invoke-RestMethod http://127.0.0.1:8081/v1/status | Format-List model, ctx
```

Expected: step 2 prints `RELOAD OK … restarted … changed=args`; step 3 shows the new model
and context; the session keeps answering because the canonical id (`local-model`) is
re-probed before the command returns.

## 7. Where this lives (maintainers)

- `Llamacpp_Model_launcher/core/control_server.py` — HTTP thread, Host guard, per-route
  dispatch, reload gate (`_reload_lock`).
- `Llamacpp_Model_launcher/ui/main_window.py` — `_config_fingerprint`, `_config_diff`,
  `_ctl_reload` (preflight → panel-from-disk → unload-wait → relaunch → rebaseline).
- `D:\dsh\DSH_Improvements\model-orchestrator\Swap-Model.ps1` — `'Reload'` action and the
  `Status` provenance cross-check (`Invoke-LauncherControl`).
