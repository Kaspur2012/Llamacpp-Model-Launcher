# ui/main_window.py

import codecs
import os
import shlex
import shutil
import subprocess
import sys
import time
import webbrowser
import re
import hashlib
import json
from PyQt6.QtWidgets import (QWidget, QHBoxLayout, QSplitter, QFileDialog,
                             QMessageBox, QCheckBox, QComboBox, QLineEdit, QApplication)
from PyQt6.QtCore import QProcess, QProcessEnvironment, Qt, QTimer, QObject, QThread, pyqtSignal

from Llamacpp_Model_launcher.core import (
    ServerStatus,
    ConfigManager,
    ModelManager,
    CommandBuilder,
    Parameter
)
from Llamacpp_Model_launcher.core.platform_utils import (IS_WINDOWS, IS_MACOS, get_executable_name,
                                                         get_default_model_path_example, kill_process_tree,
                                                         is_ninfer_command, is_ninfer_params,
                                                         is_strata_command, is_strata_params,
                                                         port_in_use, http_health_ok, enable_large_page_privileges,
                                                         regenerate_greedy_config, strata_full_stop,
                                                         snapshot_process_tree, process_create_time,
                                                         find_listening_pids, process_image_name)
from Llamacpp_Model_launcher.core.strata_config import save_config
from Llamacpp_Model_launcher.core.workers import ApiRequestWorker, StabilityRequestWorker
from Llamacpp_Model_launcher.core.control_server import (
    ControlBridge, start_control_server, DEFAULT_CONTROL_PORT)

from Llamacpp_Model_launcher.system_analyzer import SystemAnalyzer
from Llamacpp_Model_launcher.tuning_wizard import TuningWizard

from .left_panel import LeftPanel
from .right_panel import RightPanel


class MainWindow(QWidget):
    @staticmethod
    def _resolve_config_path():
        """config.ini as an absolute path: the working directory's one when it exists
        (the behaviour of every earlier build), else the one next to the EXE (or next to
        run_app.py when not frozen); when neither exists, it is created next to the EXE."""
        cwd_cfg = os.path.abspath('config.ini')
        if os.path.exists(cwd_cfg):
            return cwd_cfg
        if getattr(sys, 'frozen', False):
            app_dir = os.path.dirname(os.path.abspath(sys.executable))
        else:
            main_mod = sys.modules.get('__main__')
            main_file = getattr(main_mod, '__file__', None)
            app_dir = (os.path.dirname(os.path.abspath(main_file)) if main_file
                       else os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
        return os.path.join(app_dir, 'config.ini')

    def __init__(self):
        super().__init__()
        self.process = None
        # Resolved ONCE to an absolute path, so a later change of working directory can
        # never switch config.ini (or ui_options.json, which lives beside it).
        self.config_file = self._resolve_config_path()
        self.llamacpp_dir = ''
        self.models_file = ''
        self.is_editing_new_model = False
        self.is_dirty = False
        self.previous_model_index = -1
        self.current_model_env_vars = ""  # env vars for the currently selected model
        self.current_model_llamacppdir = ""  # per-model llamacpp directory override
        # Strata bookkeeping: set at launch, used by the STOP-STRATA-equivalent unload
        self._loaded_is_strata = False
        self._loaded_port = None
        self._launched_port = None  # port the running engine was launched on (after any control override)
        self._loaded_entry = None
        self._loaded_is_llama = False
        # Read by /reload even when nothing was loaded yet
        self._loaded_port_override = None
        self._loaded_config_path = ''
        self._loaded_config_hash = ''
        self._loaded_config_snapshot = None
        self._control_abort_reason = ""
        self._pending_strata_note = ""
        # A swap driven by the control endpoint must never pop a browser window: it happens
        # unattended, dozens of times a day. Set by load_model(port_override=...), cleared by
        # any user-initiated load.
        self._control_suppress_browser = False

        self.config_manager = ConfigManager(self.config_file)
        self.model_manager = ModelManager(self.models_file)
        self.command_builder = CommandBuilder()

        self.analysis_results = None
        self.wizard_generator = None
        self.wizard_timer = QTimer(self)
        self.wizard_is_benchmarking = False
        self.output_buffer = ""
        # Trailing incomplete line kept across flushes so log lines split across
        # flush boundaries are still seen whole by the parsers.
        self.output_carry = ""
        self.output_update_timer = QTimer(self)
        self.wizard_current_timeout = 300000

        # Track KV cache entries for the current run
        self.captured_kv_entries = []

        # Track Resource Usage for Resource Guard
        self.detected_cpu_usage_mib = 0.0
        self.detected_gpu_usage_mib = {}

        # REGEX DEFINITIONS
        self.tps_regex = re.compile(
            r"^\s*eval time\s*=\s*[\d.]+\s*ms\s*/\s*\d+\s*tokens\s*\([\s\d.]+\s*ms per token,\s*([\d.]+)\s*tokens per second\)",
            re.MULTILINE
        )
        self.idle_regex = re.compile(r"all slots are idle", re.IGNORECASE)
        self.layer_count_regex = re.compile(r"n_layer\s*=\s*(\d+)", re.IGNORECASE)
        self.context_length_regex = re.compile(r"[a-zA-Z0-9_.-]+\.context_length\s+u32\s+=\s+(\d+)", re.IGNORECASE)
        # Total context of the loaded server (per-slot context x parallel), from the
        # llama.cpp context params log line ("n_ctx = 4096"). Used to convert the
        # b9870+ memory-breakdown table's context MiB into a per-token KV cost.
        self.n_ctx_regex = re.compile(r"^\s*n_ctx\s*=\s*(\d+)", re.MULTILINE)

        # Capture KV Cache stats (old format)
        self.kv_cache_regex = re.compile(r"llama_kv_cache:\s+size\s+=\s+([\d.]+)\s+MiB\s+\(\s*(\d+)\s+cells")
        # Capture KV Cache from new memory breakdown table (llama.cpp b9870+)
        # Format: |   - CUDA0 (RTX 3090)       | 24575 = 23300 + ( 1139 =   586 +       0 +     552) +         135 |
        # Groups: device_id, context_mib, compute_mib
        self.kv_memory_table_regex = re.compile(r"\|\s*-\s*(CUDA\d+)\s*\([^)]+\)\s+\|\s*[\d.]+\s*=\s*[\d.]+\s*\+\s*\([^)]*\+\s+([\d.]+)\s*\+\s+([\d.]+)\)\s*\+")

        # Capture Model Load Buffers (Resource Guard)
        self.buffer_cpu_regex = re.compile(r"load_tensors:\s+CPU model buffer size\s+=\s+([\d.]+)\s+MiB", re.IGNORECASE)
        self.buffer_cuda_regex = re.compile(r"load_tensors:\s+CUDA(\d+) model buffer size\s+=\s+([\d.]+)\s+MiB",
                                            re.IGNORECASE)

        self.cuda_oom_regex_alloc = re.compile(
            r"allocating\s+([\d.]+)\s+MiB\s+on\s+device\s+(\d+):\s+cudaMalloc\s+failed:\s+out\s+of\s+memory",
            re.IGNORECASE
        )
        self.cuda_oom_regex_generic = re.compile(r"CUDA error: out of memory\s+current device: (\d+)", re.IGNORECASE)
        self.cuda_oom_regex_resource = re.compile(
            r"CUDA error:\s+the\s+resource\s+allocation\s+failed\s+current\s+device:\s+(\d+)",
            re.IGNORECASE
        )
        self.cuda_oom_regex_ggml = re.compile(
            r"ggml-cuda\.cu:\d+:\s+CUDA\s+error.*out\s+of\s+memory.*current\s+device:\s+(\d+)",
            re.IGNORECASE | re.DOTALL
        )
        # Match new format: "CUDA0   : NVIDIA GeForce RTX 3090 (24575 MiB, ..."
        self.cuda_device_regex = re.compile(r"(CUDA)?(\d+)\s*:\s+([^,(]+)\s*\(", re.IGNORECASE)
        self.metal_oom_regex = re.compile(r"ggml_metal.*error|Metal.*allocation.*fail|newBufferWithLength.*failed", re.IGNORECASE)
        self.soft_failure_regex = re.compile(r"eval time\s*=\s*0\.00\s*ms\s*/\s*1\s*tokens", re.IGNORECASE)

        self.wizard_found_layers = None
        self.wizard_found_context = None
        self.wizard_probe_n_ctx = None
        self.wizard_error_details = None
        self.wizard_found_expert_count = False
        self.wizard_found_qwen3vl = False
        self.wizard_found_gpus = []
        self.wizard_tps_results = []
        self.benchmark_timeout_timer = None
        self.wizard = None
        self.wizard_current_is_viability_check = False
        self.wizard_awaiting_idle_signal = False
        self.wizard_idle_signal_received = False
        self.wizard_saw_soft_failure_artifact = False
        self.best_params_snapshot = ""

        self._init_ui()
        self._connect_signals()

        self.load_config()
        resolved_models_file = self._handle_startup_models_file()
        if resolved_models_file:
            self.models_file = resolved_models_file
        self.populate_model_dropdown(resolved_models_file)
        if resolved_models_file:
            self.update_path_labels()

        # Local control endpoint: lets Swap-Model.ps1 (and anything else) drive THIS window's
        # start/stop, so the launcher stays the parent of the engine and the user sees the real
        # load log, status colour and tokens/s instead of a detached cmd window.
        self.control_bridge = ControlBridge(self)
        self.control_bridge.start_requested.connect(self._ctl_start)
        self.control_bridge.stop_requested.connect(self._ctl_stop)
        self.control_bridge.status_requested.connect(self._ctl_status)
        self.control_bridge.reload_requested.connect(self._ctl_reload)
        self.control_server, self.control_error = start_control_server(
            self.control_bridge, self._control_port())
        self.log_diagnostic(f"[CONFIG] using {self.config_file}")
        if self.control_server is None:
            self.log_diagnostic(f"[CONTROL] not listening: {self.control_error}")
        else:
            self.log_diagnostic(f"[CONTROL] listening on http://127.0.0.1:{self._control_port()}")

        # Restore the user's Web-UI choices; persist every change so a relaunch does not
        # silently turn the browser popup back on.
        self._load_ui_options()
        self.left_panel.webui_checkbox.toggled.connect(lambda v: self._save_ui_option('enable_webui', v))
        self.left_panel.open_on_load_checkbox.toggled.connect(lambda v: self._save_ui_option('auto_open_webui', v))

        # Periodic card-heal tick: recovers an abandoned two-phase pre-shrink (CARD-SHRUNK
        # with no re-run) while the user only chats - nothing else invokes the router then.
        # 0 disables. SelfHeal skips silently when the card already matches.
        self._server_status = None
        try:
            import configparser
            _cfg = configparser.ConfigParser(interpolation=None)
            _cfg.read(self.config_file, encoding='utf-8')
            heal_minutes = _cfg.getint('Hooks', 'periodic_heal_minutes', fallback=3)
        except Exception:
            heal_minutes = 3
        if heal_minutes > 0:
            self.card_heal_timer = QTimer(self)
            self.card_heal_timer.setInterval(heal_minutes * 60 * 1000)
            self.card_heal_timer.timeout.connect(self._periodic_card_heal)
            self.card_heal_timer.start()

    def _set_server_status(self, status):
        # Track the status locally so the periodic card-heal tick knows when an engine is LOADED.
        self._server_status = status
        self.left_panel.set_status(status)

    def _periodic_card_heal(self):
        # Fire-and-forget SelfHeal tick. Never passes -Entry: a tick carrying an entry would
        # race a legitimate pending pre-shrink's entry-mismatch marker clear (router-side guard).
        try:
            if getattr(self, 'wizard_is_benchmarking', False):
                return
            if self._server_status != ServerStatus.LOADED:
                return
            port = self._launched_port or self._loaded_port
            if not port:
                return
            import configparser
            cfg = configparser.ConfigParser(interpolation=None)
            cfg.read(self.config_file, encoding='utf-8')
            hook_script = cfg.get('Hooks', 'post_load_hook', fallback='')
            if not hook_script or not os.path.exists(hook_script):
                return
            QProcess.startDetached('pwsh', [
                '-NoProfile', '-WindowStyle', 'Hidden', '-ExecutionPolicy', 'Bypass',
                '-File', hook_script,
                '-Action', 'SelfHeal', '-Periodic', '-Port', str(port)
            ])
            # Diagnostics only - never the output pane (would spam every few minutes).
            self.log_diagnostic(f"[DIAGNOSTICS] Periodic card-heal tick fired (port {port})")
        except Exception as e:
            self.log_diagnostic(f"[DIAGNOSTICS] Periodic card-heal tick failed: {e}")

    def _init_ui(self):
        self.setWindowTitle('Llama.cpp Model Launcher')
        self.setGeometry(100, 100, 1450, 900)
        main_layout = QHBoxLayout(self)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        main_layout.addWidget(splitter)

        self.left_panel = LeftPanel()
        self.right_panel = RightPanel()

        splitter.addWidget(self.left_panel)
        splitter.addWidget(self.right_panel)
        splitter.setSizes([1050, 400])

        self.wizard_timer.timeout.connect(self._process_next_wizard_step)
        self.output_update_timer.setInterval(100)
        self.output_update_timer.timeout.connect(self.flush_output_buffer)

    def _connect_signals(self):
        # Left Panel Signals
        self.left_panel.dir_browse_clicked.connect(self.browse_llamacpp_directory)
        self.left_panel.file_browse_clicked.connect(self.browse_models_file)
        self.left_panel.model_selected.connect(self.model_selected)
        self.left_panel.load_model_clicked.connect(self.load_model)
        self.left_panel.unload_model_clicked.connect(self.unload_model)
        self.left_panel.tune_model_clicked.connect(self.start_tuning_wizard)
        self.left_panel.tune_model_cancelled.connect(self._cancel_tuning_wizard)
        self.left_panel.exit_clicked.connect(self.close)
        self.left_panel.webui_toggled.connect(self.update_auto_open_visibility)
        self.left_panel.parameter_browser.parameter_add_requested.connect(self.add_parameter_from_browser)
        self.left_panel.run_tuning_from_summary.connect(self.resume_tuning_wizard)
        self.left_panel.tuning_cancelled.connect(self._cancel_tuning_wizard)

        # Right Panel Signals
        self.right_panel.save_clicked.connect(self.save_parameters)
        self.right_panel.delete_clicked.connect(self.delete_model)
        self.right_panel.add_new_clicked.connect(self.add_new_model)
        self.right_panel.duplicate_clicked.connect(self.duplicate_model)
        self.right_panel.reset_clicked.connect(self._reset_current_model)
        self.right_panel.dirty_state_changed.connect(lambda is_dirty: setattr(self, 'is_dirty', is_dirty))
        self.right_panel.llamacpp_dir_changed.connect(self._on_llamacpp_dir_changed)

    def _cancel_tuning_wizard(self):
        self.left_panel.append_output("\n[WIZARD] Tuning process cancelled by user.")
        self.wizard_timer.stop()
        self.wizard_generator = None
        self.wizard_is_benchmarking = False

        if self.benchmark_timeout_timer and self.benchmark_timeout_timer.isActive():
            self.benchmark_timeout_timer.stop()

        self.unload_model()
        self.left_panel.show_output_view()
        self.left_panel.set_tuning_mode(False)
        self.update_button_states()

        # Step 4: Clean up snapshot on cancel
        if hasattr(self, '_wizard_env_vars'): del self._wizard_env_vars
        if hasattr(self, '_wizard_llamacpp_dir'): del self._wizard_llamacpp_dir

    def log_diagnostic(self, message):
        # Print to console for debugging
        print(message)
        # Append to UI for the user to see progress
        if hasattr(self, 'left_panel'):
            self.left_panel.append_output(message)

    def handle_stdout(self):
        try:
            # Incremental decoder (one per launch): a UTF-8 character split across two reads
            # is completed on the next read instead of being dropped.
            decoder = getattr(self, '_stdout_decoder', None)
            if decoder is None:
                decoder = self._stdout_decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
            data = decoder.decode(self.process.readAllStandardOutput().data())
            if self.output_carry:
                data = self.output_carry + data
                self.output_carry = ""
            self.output_buffer += data
            if not self.output_update_timer.isActive(): self.output_update_timer.start()

            if self.analysis_results is not None:
                # 1. Capture KV Stats (old format: llama_kv_cache line)
                kv_matches = self.kv_cache_regex.finditer(self.output_buffer) if self.wizard_current_is_viability_check == 'kv_probe' else []
                found_new_kv = False
                for match in kv_matches:
                    try:
                        size_mib = float(match.group(1))
                        cells = int(match.group(2))
                        entry = (size_mib, cells)
                        if entry not in self.captured_kv_entries:
                            self.captured_kv_entries.append(entry)
                            found_new_kv = True
                            if cells > 0:
                                total_mib = sum(e[0] for e in self.captured_kv_entries)
                                mb_per_token = total_mib / cells
                                self.analysis_results['kv_mb_per_token'] = mb_per_token
                                print(
                                    f"[DIAGNOSTICS] KV Cache Detected: {size_mib} MiB. Total Unique: {total_mib} MiB. Cost: {mb_per_token:.4f} MB/token")
                    except (ValueError, IndexError):
                        pass

                # 1b. Capture KV Stats from new memory breakdown table (llama.cpp b9870+)
                if self.wizard_current_is_viability_check == 'kv_probe' and self.analysis_results.get('kv_mb_per_token', 0) <= 0:
                    if self.wizard_probe_n_ctx is None:
                        nctx_match = self.n_ctx_regex.search(self.output_buffer)
                        if nctx_match:
                            try:
                                self.wizard_probe_n_ctx = int(nctx_match.group(1))
                            except ValueError:
                                pass
                    mem_table_matches = self.kv_memory_table_regex.finditer(self.output_buffer)
                    for match in mem_table_matches:
                        try:
                            device_label = match.group(1)  # e.g. "CUDA0"
                            context_mib = float(match.group(2))  # context (KV cache) MiB
                            if context_mib > 0:
                                # Total tokens in the loaded context. The wizard probe loads
                                # with -c 4096 and llama-server's default --parallel of 1 slot,
                                # but we prefer the exact n_ctx from the log when available
                                # (it already includes any --parallel scaling).
                                probe_ctx = 4096
                                for p in self.right_panel.get_parameters():
                                    if p.key == '-c':
                                        try:
                                            probe_ctx = int(float(p.value))
                                        except (ValueError, TypeError):
                                            pass
                                total_tokens = self.wizard_probe_n_ctx if self.wizard_probe_n_ctx else probe_ctx
                                entry = (context_mib, device_label)
                                if entry not in self.captured_kv_entries:
                                    self.captured_kv_entries.append(entry)
                                    found_new_kv = True
                                    total_mib = sum(e[0] for e in self.captured_kv_entries if isinstance(e[0], (int, float)))
                                    if total_tokens > 0:
                                        mb_per_token = total_mib / total_tokens
                                        self.analysis_results['kv_mb_per_token'] = mb_per_token
                                        print(f"[DIAGNOSTICS] KV Cache (memory table) {device_label}: {context_mib} MiB context. Cost: {mb_per_token:.4f} MB/token")
                        except (ValueError, IndexError):
                            pass

                # Early Probe Exit
                if found_new_kv and self.wizard_is_benchmarking and self.wizard_current_is_viability_check == "kv_probe":
                    self.left_panel.append_output("[WIZARD] KV Cache stats captured. Stopping probe early.")
                    self.unload_model()

                # 2. Resource Guard: Capture Model Buffers
                # CPU
                cpu_matches = self.buffer_cpu_regex.finditer(self.output_buffer)
                for match in cpu_matches:
                    try:
                        self.detected_cpu_usage_mib += float(match.group(1))
                    except ValueError:
                        pass

                # CUDA
                cuda_matches = self.buffer_cuda_regex.finditer(self.output_buffer)
                for match in cuda_matches:
                    try:
                        dev_id = int(match.group(1))
                        size = float(match.group(2))
                        self.detected_gpu_usage_mib[dev_id] = self.detected_gpu_usage_mib.get(dev_id, 0.0) + size
                    except ValueError:
                        pass

                # 3. Resource Guard: Active Protection
                # If CPU usage is dangerously close to Free RAM, abort to prevent freezing
                # MODIFIED: Check user preference 'ensure_safe_overhead'
                should_check_resources = True
                if self.wizard and hasattr(self.wizard, 'ensure_safe_overhead'):
                    should_check_resources = self.wizard.ensure_safe_overhead

                if should_check_resources and self.detected_cpu_usage_mib > 0:
                    free_ram_mib = self.analysis_results.get('ram', {}).get('free_gb', 0) * 1024
                    # 128 MB Safety Buffer for OS response
                    if self.detected_cpu_usage_mib > (free_ram_mib - 128):
                        print(
                            f"[RESOURCE GUARD] RAM Critical: Used {self.detected_cpu_usage_mib:.1f} MiB > Available {free_ram_mib:.1f} MiB")
                        self.left_panel.append_output(
                            f"\n[RESOURCE GUARD] Critical RAM usage detected ({self.detected_cpu_usage_mib / 1024:.1f} GB). Killing process to prevent system freeze.")
                        self.wizard_error_details = {
                            'type': 'resource_guard',
                            'resource': 'ram',
                            'detected_mib': self.detected_cpu_usage_mib,
                            'limit_mib': free_ram_mib
                        }
                        self.unload_model()

            if self.wizard_is_benchmarking and self.wizard_current_is_viability_check == "layer_extraction":
                layer_match = self.layer_count_regex.search(self.output_buffer)
                if layer_match and self.wizard_found_layers is None:
                    try:
                        self.wizard_found_layers = int(layer_match.group(1))
                        self.left_panel.append_output(f"[WIZARD] Found n_layer = {self.wizard_found_layers}")
                    except (ValueError, IndexError):
                        pass

                # --- NEW: Truth-based Architecture Detection ---

                # --- NEW: Truth-based Architecture Detection (Strict Value Check) ---
                moe_match = re.search(r"\.expert_count\s+u32\s+=\s+(\d+)", self.output_buffer)
                if not self.wizard_found_expert_count and moe_match:
                    count = int(moe_match.group(1))
                    if count > 0:
                        self.wizard_found_expert_count = True
                        self.left_panel.append_output(f"[WIZARD] Detected MoE signature (Count: {count}).")

                # --- NEW: Truth-based Architecture Detection (print_info) ---
                n_expert_match = re.search(r"print_info:\s*n_expert\s*=\s*(\d+)", self.output_buffer)
                if not self.wizard_found_expert_count and n_expert_match:
                    count = int(n_expert_match.group(1))
                    if count > 0:
                        self.wizard_found_expert_count = True
                        self.left_panel.append_output(f"[WIZARD] Detected MoE signature (n_expert = {count}).")
                if not self.wizard_found_qwen3vl and "qwen3vl" in self.output_buffer.lower():

                    self.wizard_found_qwen3vl = True

                    self.left_panel.append_output("[WIZARD] Detected Qwen3-VL signature.")

                # -----------------------------------------------

                context_match = self.context_length_regex.search(self.output_buffer)
                if context_match and self.wizard_found_context is None:
                    try:
                        self.wizard_found_context = int(context_match.group(1))
                        self.left_panel.append_output(
                            f"[WIZARD] Found model's max context = {self.wizard_found_context:,}")
                    except (ValueError, IndexError):
                        pass

                gpu_matches = self.cuda_device_regex.finditer(self.output_buffer)
                for match in gpu_matches:
                    try:
                        # New regex: groups = (cuda_prefix, id, name) or (id, name) for old format
                        if match.lastindex >= 3:
                            gpu_id = int(match.group(2))
                            gpu_name = match.group(3).strip()
                        else:
                            gpu_id = int(match.group(1))
                            gpu_name = match.group(2).strip()
                        if not any(g['id'] == gpu_id for g in self.wizard_found_gpus):
                            self.wizard_found_gpus.append({'id': gpu_id, 'name': gpu_name})
                    except (ValueError, IndexError):
                        pass

                if self.wizard_found_layers is not None and len(
                        self.wizard_found_gpus) > 0 and self.wizard_found_context is not None:
                    self.unload_model()

            if self.wizard_is_benchmarking and self.wizard_current_is_viability_check:
                oom_match_alloc = self.cuda_oom_regex_alloc.search(self.output_buffer)
                oom_match_generic = self.cuda_oom_regex_generic.search(self.output_buffer)
                oom_match_resource = self.cuda_oom_regex_resource.search(self.output_buffer)
                oom_match_ggml = self.cuda_oom_regex_ggml.search(self.output_buffer)
                oom_match = oom_match_alloc or oom_match_generic or oom_match_resource or oom_match_ggml

                if oom_match and self.wizard_error_details is None:
                    size_mib, device_id = 0.0, -1
                    if oom_match == oom_match_alloc:
                        size_mib = float(oom_match.group(1))
                        device_id = int(oom_match.group(2))
                    else:
                        device_id = int(oom_match.group(1))

                    self.wizard_error_details = {
                        'type': 'oom',
                        'size_mib': size_mib,
                        'device_id': device_id
                    }
                    self.log_diagnostic(f"[DIAGNOSTICS] Captured OOM error: {self.wizard_error_details}")

        except Exception as e:
            self.output_buffer += f"\n--- Error reading output: {e} ---\n"

    def process_finished(self):
        # Flush any held-back partial line before the final parse/flush
        if self.output_carry:
            self.output_buffer += self.output_carry + "\n"
            self.output_carry = ""
        self.handle_stdout()
        self.flush_output_buffer()

        original_status_label = self.left_panel.status_label.text()
        log_msg = "\n" + "=" * 80 + f"\n--- Process Finished ---"
        self.left_panel.append_output(log_msg)
        self.log_diagnostic(f"[DIAGNOSTICS] QProcess finished signal received. Original status: {original_status_label}")

        is_error = 'Loading...' in original_status_label
        self._set_server_status(ServerStatus.ERROR if is_error else ServerStatus.UNLOADED)
        self.process = None;
        self.update_button_states()

        if self.wizard_is_benchmarking:
            if self.benchmark_timeout_timer and self.benchmark_timeout_timer.isActive():
                self.benchmark_timeout_timer.stop()

            if self.wizard_current_is_viability_check:
                try:
                    if self.wizard_current_is_viability_check == "layer_extraction":
                        result = {
                            'success': self.wizard_found_layers is not None and self.wizard_found_context is not None,
                            'layers': self.wizard_found_layers,
                            'gpus': self.wizard_found_gpus,
                            'max_context': self.wizard_found_context,
                            'is_moe': self.wizard_found_expert_count,
                            'is_qwen3vl': self.wizard_found_qwen3vl,
                            'error': '' if (
                                    self.wizard_found_layers and self.wizard_found_context) else 'Could not find all required metadata'
                        }
                        self.log_diagnostic(f"[DIAGNOSTICS] Layer extraction finished. Result: {result}")
                        
                        # --- NEW: Interactive Prompts based on Truth ---
                        current_params = {p.key: p.value for p in self.right_panel.get_parameters()}

                        # 1. Vision Check (Qwen3-VL specific)
                        if self.wizard_found_qwen3vl and '--mmproj' not in current_params:
                            reply = QMessageBox.question(
                                self, "Vision Model Detected",
                                "This model appears to be a Vision Language Model (Qwen3-VL).\nTo use image inputs, a Multimodal Projector (--mmproj) is required.\n\nDo you want to select one now?",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No
                            )
                            if reply == QMessageBox.StandardButton.Yes:
                                mmproj_file, _ = QFileDialog.getOpenFileName(self, "Select Multimodal Projector", "", "GGUF Files (*.gguf);;All Files (*.*)")
                                if mmproj_file:
                                    self._update_editor_params({'--mmproj': mmproj_file})
                                    self.wizard.initial_params['--mmproj'] = mmproj_file

                        # 2. Draft Model Check (Dense)
                        if not self.wizard_found_expert_count and '-md' not in current_params and '--model-draft' not in current_params:
                            reply = QMessageBox.question(
                                self, "Speculative Decoding", 
                                "This model appears to be Dense (Non-MoE).\nDo you want to select a Draft Model for Speculative Decoding optimization?",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No
                            )
                            if reply == QMessageBox.StandardButton.Yes:
                                draft_file, _ = QFileDialog.getOpenFileName(self, "Select Draft Model File", "", "GGUF Files (*.gguf)")
                                if draft_file:
                                    self._update_editor_params({'-md': draft_file})
                                    self.wizard.initial_params['-md'] = draft_file

                        
                        # --- NEW: Conflict Resolution (Vision vs Draft) ---
                        # Re-read params to catch user selections from prompts above
                        current_params_map = {p.key: p.value for p in self.right_panel.get_parameters()}
                        has_vision = '--mmproj' in current_params_map
                        has_draft = '-md' in current_params_map or '--model-draft' in current_params_map

                        if has_vision and has_draft:
                            box = QMessageBox(self)
                            box.setIcon(QMessageBox.Icon.Warning)
                            box.setWindowTitle("Incompatible Features")
                            box.setText("Vision Models (--mmproj) and Speculative Decoding (-md) are generally incompatible or unstable when used together.")
                            box.setInformativeText("Please choose which feature to keep for this tuning session:")

                            btn_vision = box.addButton("Keep Vision Only", QMessageBox.ButtonRole.ActionRole)
                            btn_draft = box.addButton("Keep Draft Only", QMessageBox.ButtonRole.ActionRole)

                            box.exec()

                            if box.clickedButton() == btn_vision:
                                # Remove Draft params
                                self._update_editor_params({
                                    '-md': 'REMOVE', 
                                    '--model-draft': 'REMOVE', 
                                    '-ngld': 'REMOVE', 
                                    '--cache-type-k-draft': 'REMOVE', 
                                    '--cache-type-v-draft': 'REMOVE'
                                })
                                # Update wizard memory
                                if '-md' in self.wizard.initial_params: del self.wizard.initial_params['-md']
                                if '--model-draft' in self.wizard.initial_params: del self.wizard.initial_params['--model-draft']
                                self.left_panel.append_output("[WIZARD] Removed Draft Model to prioritize Vision.")
                            else:
                                # Remove Vision params
                                self._update_editor_params({'--mmproj': 'REMOVE'})
                                # Update wizard memory
                                if '--mmproj' in self.wizard.initial_params: del self.wizard.initial_params['--mmproj']
                                self.left_panel.append_output("[WIZARD] Removed Vision Projector to prioritize Speculative Decoding.")

                        self._advance_wizard(result)

                    elif self.wizard_current_is_viability_check == "ngl_testing":
                        was_successful = (not is_error) and self.wizard_idle_signal_received and \
                                         (not self.wizard_saw_soft_failure_artifact) and (
                                                 self.wizard_error_details is None)

                        if was_successful:
                            print(
                                "[DIAGNOSTICS] Viability test PASSED: Idle signal received, no crash, no OOM, no soft failure.")
                            self.left_panel.append_output("[WIZARD] Inference stability test PASSED.")
                        else:
                            print(
                                f"[DIAGNOSTICS] Viability test FAILED: Idle received: {self.wizard_idle_signal_received}, "
                                f"Server crashed: {is_error}, Soft Failure: {self.wizard_saw_soft_failure_artifact}, "
                                f"OOM Detected: {self.wizard_error_details is not None}")
                            self.left_panel.append_output("[WIZARD] Inference stability test FAILED.")

                        self.wizard_awaiting_idle_signal = False
                        self.wizard_idle_signal_received = False
                        self.wizard_saw_soft_failure_artifact = False

                        # Pass back tracked usage data
                        result = {
                            'success': was_successful,
                            'error_details': self.wizard_error_details or {},
                            'resource_usage': {
                                'cpu_mib': self.detected_cpu_usage_mib,
                                'gpu_mib': self.detected_gpu_usage_mib
                            },
                            'last_loaded_vram': self.wizard_last_loaded_vram
                        }
                        self._advance_wizard(result)

                    elif self.wizard_current_is_viability_check == "kv_probe":
                        # Probe is considered successful if we captured any KV data, regardless of clean exit
                        captured_data = self.analysis_results.get('kv_mb_per_token', 0.0) > 0
                        self.log_diagnostic(f"[DIAGNOSTICS] KV Probe finished. Captured data: {captured_data}")
                        self._advance_wizard()  # Just advance, the wizard checks the shared analysis dict

                    elif self.wizard_current_is_viability_check == "resource_probe":
                        result = getattr(self, 'wizard_resource_probe_result', None)
                        if result is None:
                            result = {'success': False, 'error': 'Server crashed or closed before measurement'}
                        self.log_diagnostic(f"[DIAGNOSTICS] Resource probe finished. Result: {result}")
                        self._advance_wizard(result)

                except StopIteration:
                    self._finish_tuning_wizard()

            elif is_error:
                self.wizard_is_benchmarking = False
                result = {'success': False, 'error': 'Server crashed during load'}
                current_params_list = [p._asdict() for p in self.right_panel.get_parameters()]
                result['params_used'] = dict(current_params_list)
                log_msg = f"[WIZARD CRITICAL] Server crashed during load. Aborting this step."
                self.left_panel.append_output(log_msg)
                self.log_diagnostic(f"[DIAGNOSTICS] Server crashed. Sending failure result to wizard generator.")
                self._advance_wizard(result)

    def _advance_wizard(self, send_value=None):
        """Sends a value to the wizard generator and processes the next action it yields."""
        try:
            if not self.wizard_generator:
                self.wizard_timer.stop()
                return

            action = self.wizard_generator.send(send_value) if send_value is not None else next(self.wizard_generator)
            self._process_wizard_action(action)

        except StopIteration:
            self._finish_tuning_wizard()

    def _process_next_wizard_step(self):
        """Wrapper to call _advance_wizard without sending a value."""
        self._advance_wizard()

    def _process_wizard_action(self, action):
        """Processes a single action dictionary from the wizard."""
        self.log_diagnostic(f"[DIAGNOSTICS] Wizard action received: {action}")

        action_type = action.get('action')

        if action_type == 'log':
            self.left_panel.append_output(f"[WIZARD] {action['message']}")
            self.wizard_timer.start(100)
        elif action_type == 'update_params':
            self.left_panel.append_output(f"[WIZARD] Applying new parameters: {action['params']}")
            self._update_editor_params(action['params'])
            self.wizard_timer.start(100)
        elif action_type == 'save_best_params':
            self.left_panel.append_output(f"[WIZARD] Saving current configuration as the best so far.")
            current_params = self.right_panel.get_parameters()
            self.best_params_snapshot = self.command_builder.build(current_params)
            self.wizard_timer.start(100)
        elif action_type == 'restore_best_params':
            self.left_panel.append_output(f"[WIZARD] Restoring the best known configuration.")
            self._restore_params_from_snapshot()
            self.wizard_timer.start(100)
        elif action_type == 'show_summary_view':
            self.wizard_timer.stop()
            self.left_panel.display_summary(action['data'])
            self.left_panel.show_summary_view()
        elif action_type == 'confirm_single_gpu_failure':
            self.wizard_timer.stop()
            msg_box = QMessageBox(self)
            msg_box.setIcon(QMessageBox.Icon.Warning)
            msg_box.setWindowTitle("Single GPU Load Failed")
            msg_box.setText(
                "The 'Single GPU Only' strategy failed. This is likely because the current context size (`-c`) requires more VRAM than your primary GPU has available.")
            msg_box.setInformativeText("How would you like to proceed?")
            multi_gpu_button = msg_box.addButton("Try Multi-GPU Instead", QMessageBox.ButtonRole.ActionRole)
            manual_button = msg_box.addButton("Abort & Adjust Manually", QMessageBox.ButtonRole.RejectRole)
            msg_box.exec()
            user_choice = 'abort'
            if msg_box.clickedButton() == multi_gpu_button:
                user_choice = 'try_multi'
            self._advance_wizard(user_choice)

        # --- MODIFIED: Added probe_kv_stats to list of launch actions ---
        elif action_type == 'measure_live_resources':
            self.wizard_timer.stop()
            self.wizard_is_benchmarking = True
            self.wizard_current_is_viability_check = "resource_probe"
            self.wizard_resource_probe_result = None
            self.load_model()

            timeout = action.get('timeout_ms', 60000)
            self._setup_benchmark_timer()
            self.benchmark_timeout_timer.start(timeout)

        elif action_type == 'extract_layer_count' or action_type == 'test_ngl_value' or action_type == 'load_and_benchmark' or action_type == 'probe_kv_stats':
            self.wizard_timer.stop()
            self.wizard_is_benchmarking = True

            if action_type == 'extract_layer_count':
                self.wizard_current_is_viability_check = "layer_extraction"
                self.wizard_found_layers = None
                self.wizard_found_context = None
                self.wizard_found_gpus = []
                self.wizard_found_expert_count = False
                self.wizard_found_qwen3vl = False
            elif action_type == 'test_ngl_value':
                self.wizard_current_is_viability_check = "ngl_testing"
                self.wizard_error_details = None
                self.wizard_awaiting_idle_signal = False
                self.wizard_idle_signal_received = False
                self.wizard_saw_soft_failure_artifact = False
            elif action_type == 'probe_kv_stats':
                self.wizard_current_is_viability_check = "kv_probe"
                self.wizard_error_details = None
                self.wizard_probe_n_ctx = None
            else:  # load_and_benchmark
                self.wizard_current_is_viability_check = False
                self.wizard_current_timeout = action.get('timeout_ms', 300000)

            self.load_model()
            self._setup_benchmark_timer()
            timeout = action.get('timeout_ms', 120000)
            self.left_panel.append_output(f"[WIZARD] Setting test timeout to {timeout / 1000:.0f} seconds.")
            self.benchmark_timeout_timer.start(timeout)
        else:
            self.wizard_timer.start(100)

    def resume_tuning_wizard(self, user_choices):
        """Receives user choices from the summary view and continues the wizard."""
        self.left_panel.show_output_view()
        self.left_panel.append_output(f"\n[WIZARD] User has confirmed settings. Resuming tuning process...")
        self._advance_wizard(user_choices)

    def _reload_editor_for_model(self, index):
        if index == -1: self.right_panel.populate([], ""); return
        self.is_editing_new_model = False
        current_name = self.left_panel.model_dropdown.itemText(index)
        if not current_name: self.right_panel.populate([], ""); return
        command_str = self.model_manager.models.get(current_name, "")
        command_parts = self.command_builder.parse(command_str)
        llamacpp_dirs = self.model_manager._get_model_llamacppdirs()
        model_dir = llamacpp_dirs.get(current_name, "")
        is_ninfer = is_ninfer_command(command_str)
        is_strata = is_strata_command(command_str)
        self.right_panel.populate(command_parts, current_name, self.current_model_env_vars, model_dir, is_ninfer=is_ninfer, is_strata=is_strata)
        # Update parameter browser for NInfer vs Llama.cpp
        self._update_parameter_browser_for_model(command_parts)

    def model_selected(self, index):
        self.analysis_results = None
        self.current_model_llamacppdir = ""
        if index == -1 or index == self.previous_model_index: return
        # Remember which model the user asked for; a Save below rebuilds the
        # dropdown, which can reorder or re-index entries.
        target_name = self.left_panel.model_dropdown.itemText(index)
        if self.is_dirty:
            reply = QMessageBox.question(self, 'Unsaved Changes', "Save unsaved changes before switching?",
                                         QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
                                         QMessageBox.StandardButton.Cancel)
            if reply == QMessageBox.StandardButton.Save:
                if self.save_parameters():
                    # Continue with the user's original switch request. Re-resolve
                    # the target by name because the save may have rebuilt the
                    # dropdown (renames reorder it).
                    new_index = self.left_panel.model_dropdown.findText(target_name)
                    if new_index >= 0 and new_index != self.previous_model_index:
                        index = new_index
                    else:
                        return  # target no longer exists or we're already on it
                else:
                    # Save failed — stay on the current model, don't lose anything
                    self.left_panel.set_dropdown_index(self.previous_model_index)
                    return
            elif reply == QMessageBox.StandardButton.Cancel:
                self.left_panel.set_dropdown_index(self.previous_model_index)
                return
            elif reply == QMessageBox.StandardButton.Discard:
                # A launch may have provisionally written unsaved Strata config
                # edits to the JSON file; discarding must undo that too.
                self.right_panel.revert_strata_config_file()
            # Discard: fall through — right_panel.populate() clears the dirty state
        self._reload_editor_for_model(index)
        self.previous_model_index = index
        # Load env vars for the selected model
        model_name = self.left_panel.model_dropdown.currentText()
        env_vars_dict = self.model_manager._get_model_env_vars()
        self.current_model_env_vars = env_vars_dict.get(model_name, "")
        self.right_panel.set_env_vars(self.current_model_env_vars)
        llamacpp_dirs = self.model_manager._get_model_llamacppdirs()
        self.current_model_llamacppdir = llamacpp_dirs.get(model_name, "")
        self.right_panel.set_llamacpp_dir(self.current_model_llamacppdir)

    def _on_llamacpp_dir_changed(self, new_dir):
        """Track the per-model directory as the user types/browses."""
        self.current_model_llamacppdir = new_dir

    def _reset_current_model(self):
        self._reload_editor_for_model(self.left_panel.model_dropdown.currentIndex())
        model_name = self.left_panel.model_dropdown.currentText()
        env_vars_dict = self.model_manager._get_model_env_vars()
        self.current_model_env_vars = env_vars_dict.get(model_name, "")
        self.right_panel.set_env_vars(self.current_model_env_vars)
        llamacpp_dirs = self.model_manager._get_model_llamacppdirs()
        self.current_model_llamacppdir = llamacpp_dirs.get(model_name, "")
        self.right_panel.set_llamacpp_dir(self.current_model_llamacppdir)

    def _update_parameter_browser_for_model(self, command_parts):
        """Switch the parameter browser between Llama.cpp, NInfer and Strata parameter sets."""
        if is_strata_params(command_parts):
            engine = 'strata'
        elif is_ninfer_params(command_parts):
            engine = 'ninfer'
        else:
            engine = 'llama'
        self.left_panel.parameter_browser.set_mode(engine)
        # Enable/disable tuning wizard button based on model type
        if engine == 'ninfer':
            self.left_panel.tuning_wizard_button.setEnabled(False)
            self.left_panel.tuning_wizard_button.setToolTip("Tuning Wizard is not available for NInfer models")
        elif engine == 'strata':
            self.left_panel.tuning_wizard_button.setEnabled(False)
            self.left_panel.tuning_wizard_button.setToolTip(
                "Tuning Wizard is not available for Strata models — tune the JSON config file instead")
        else:
            self.left_panel.tuning_wizard_button.setEnabled(True)
            self.left_panel.tuning_wizard_button.setToolTip("")

    def _is_current_ninfer(self) -> bool:
        """Check if the currently loaded model is an NInfer model."""
        params = self.right_panel.get_parameters()
        return is_ninfer_params(params)

    def add_parameter_from_browser(self, param_data, input_widget):
        value = None
        if isinstance(input_widget, QCheckBox):
            if not input_widget.isChecked(): return
            value = None
        elif isinstance(input_widget, QComboBox):
            value = input_widget.currentText()
        elif isinstance(input_widget, QLineEdit):
            value = input_widget.text().strip()
        # strata.exe engine flags live in the config JSON's args array, not the
        # serve/server.py command line — route them into the Strata Config panel.
        if param_data.get('target') == 'strata_args':
            if not self.right_panel.strata_panel.is_loaded():
                QMessageBox.warning(self, "Not Available",
                                    "This flag belongs to the Strata config (Engine Args), "
                                    "but no config file is loaded for this profile.")
                return
            self.right_panel.add_strata_arg(param_data['prefix'], value)
            self.right_panel._mark_as_dirty()
            return
        self.right_panel.add_parameter_row(param_data['prefix'], value)
        # --- FIX: Trigger dirty state so the asterisk appears ---
        self.right_panel._mark_as_dirty()

    def add_new_model(self):
        if self.is_dirty:
            reply = QMessageBox.question(self, 'Unsaved Changes', "Save unsaved changes first?",
                                         QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
                                         QMessageBox.StandardButton.Cancel)
            if reply == QMessageBox.StandardButton.Save:
                if not self.save_parameters():
                    return
            elif reply == QMessageBox.StandardButton.Discard:
                self.right_panel.revert_strata_config_file()
            else:
                return
        self.is_editing_new_model = True
        base_name, new_name, count = "New Model", "New Model", 1
        while new_name in self.model_manager.models:
            count += 1;
            new_name = f"{base_name} {count}"
        default_params = [
            Parameter('Executable', get_executable_name()), Parameter('-m', get_default_model_path_example()),
            Parameter('-c', '4096'), Parameter('--jinja', None), Parameter('--temp', '0.7'),
            Parameter('--top-k', '40'), Parameter('--top-p', '0.95'), Parameter('--min-p', '0.05'),
        ]
        self.left_panel.set_dropdown_index(-1)
        self.right_panel.populate(default_params, new_name, "", "")
        self.current_model_env_vars = ""
        QMessageBox.information(self, "Pro Tip",
                                "For best output quality, find recommended sampling parameters from the model's creator.")

    def delete_model(self):
        model_to_delete = self.left_panel.model_dropdown.currentText()
        if not model_to_delete: QMessageBox.warning(self, "Warning", "No model selected."); return
        reply = QMessageBox.question(self, 'Confirm Deletion', f"Permanently delete '{model_to_delete}'?",
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                     QMessageBox.StandardButton.No)
        if reply == QMessageBox.StandardButton.Yes:
            success, message = self.model_manager.delete_model(model_to_delete)
            if success:
                QMessageBox.information(self, "Success", message);
                self.populate_model_dropdown()
            else:
                QMessageBox.critical(self, "File Error", message)

    def save_parameters(self):
        """Saves the current editor content. Returns True on success, False on failure."""
        new_name = self.right_panel.get_model_name()
        if not new_name: QMessageBox.warning(self, "Input Error", "Model name cannot be empty."); return False
        params_from_editor = self.right_panel.get_parameters()
        is_ninfer = is_ninfer_params(params_from_editor)
        is_strata = is_strata_params(params_from_editor)
        new_command = self.command_builder.build(params_from_editor, is_ninfer=is_ninfer,
                                                 is_strata=is_strata)
        # Strata: write the JSON config first (with .bak backup); if that fails,
        # save nothing so the two files never disagree.
        strata_note = ""
        if is_strata:
            try:
                cfg = self.right_panel.get_strata_config()
            except ValueError as e:  # strata_config.ConfigValueError: an edited JSON value is invalid
                QMessageBox.critical(self, "Config Save Failed",
                                     f"The Strata config has an invalid value:\n\n{e}\n\nNothing was saved.")
                return False
            if cfg is not None:
                cfg_path = self.right_panel.strata_config_path()
                ok, err = save_config(cfg_path, cfg)
                if not ok:
                    QMessageBox.critical(self, "Config Save Failed",
                                         f"Could not write the Strata config:\n\n{err}\n\nNothing was saved.")
                    return False
                self.right_panel.mark_strata_config_saved(cfg)
                strata_note = (f"\nStrata config saved: {cfg_path}"
                               f"\n(previous file kept as {cfg_path}.bak)")
        env_vars_text = self.right_panel.get_env_vars()
        old_name = ""
        if not self.is_editing_new_model and self.previous_model_index != -1:
            old_name = self.left_panel.model_dropdown.itemText(self.previous_model_index)
        self.model_manager.env_vars_to_save = env_vars_text
        self.model_manager.llamacppdir_to_save = self.right_panel.get_llamacpp_dir()
        success, message = self.model_manager.save_model(old_name, new_name, new_command, self.is_editing_new_model)
        if success:
            QMessageBox.information(self, "Success", message + strata_note)
            self.is_editing_new_model = False
            self.right_panel.clear_dirty_state()
            self.current_model_env_vars = env_vars_text
            current_selection = self.populate_model_dropdown()
            if new_name in current_selection: self.left_panel.model_dropdown.setCurrentText(new_name)
            self.previous_model_index = self.left_panel.model_dropdown.currentIndex()
            return True
        else:
            QMessageBox.critical(self, "Error", message)
            return False

    def _write_strata_config_for_launch(self):
        """Writes the Strata config editor state to its JSON file (with .bak
        backup) so a launch starts from exactly what the editor shows — the
        same contract llama.cpp profiles have (launch from the editor, not
        from the saved file). Returns (ok, error_message)."""
        try:
            cfg = self.right_panel.get_strata_config()
        except ValueError as e:  # strata_config.ConfigValueError: an edited JSON value is invalid
            return False, f"invalid value in the config editor: {e}"
        if cfg is None:
            return True, ""
        ok, err = save_config(self.right_panel.strata_config_path(), cfg)
        if ok:
            self.right_panel.mark_strata_config_launched(cfg)
        return ok, err

    def duplicate_model(self):
        keep_edits = False
        if self.is_dirty:
            buttons = QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Cancel
            if self.right_panel.strata_config_has_unsaved():
                # The copy uses the same JSON file, so config edits cannot go to the copy only.
                question = "Save the changes (including the Strata config) before duplicating?"
            else:
                buttons |= QMessageBox.StandardButton.No
                question = ("Save the changes to this model before duplicating?\n\n"
                            "No = leave this model as saved and put the changes only in the copy.")
            reply = QMessageBox.question(self, 'Unsaved Changes', question, buttons,
                                         QMessageBox.StandardButton.Cancel)
            if reply == QMessageBox.StandardButton.Save:
                if not self.save_parameters():
                    return
            elif reply == QMessageBox.StandardButton.No:
                keep_edits = True
            else:
                return
        current_name = self.left_panel.model_dropdown.currentText()
        if not current_name: QMessageBox.warning(self, "Action Failed", "Please select a model to duplicate."); return
        base_name, new_name, count = f"{current_name} (Copy)", f"{current_name} (Copy)", 1
        while new_name in self.model_manager.models:
            count += 1;
            new_name = f"{base_name} {count}"
        self.is_editing_new_model = True
        self.left_panel.set_dropdown_index(-1)
        current_params = self.right_panel.get_parameters()
        is_ninfer = is_ninfer_params(current_params)
        is_strata = is_strata_params(current_params)
        # What the editor shows, not the saved values: unsaved env vars belong to the copy too
        self.current_model_env_vars = self.right_panel.get_env_vars()
        self.current_model_llamacppdir = self.right_panel.get_llamacpp_dir()
        self.right_panel.populate(current_params, new_name, self.current_model_env_vars, self.current_model_llamacppdir, is_ninfer=is_ninfer, is_strata=is_strata)
        if keep_edits:
            self.right_panel._mark_as_dirty()  # these edits exist nowhere else yet

    def update_auto_open_visibility(self):
        is_webui_enabled = self.left_panel.webui_checkbox.isChecked()
        self.left_panel.open_on_load_checkbox.setVisible(is_webui_enabled)
        if not is_webui_enabled: self.left_panel.open_on_load_checkbox.setChecked(False)

    def update_button_states(self):
        is_running = self.process is not None and self.process.state() != QProcess.ProcessState.NotRunning
        can_load = not is_running and bool(self.llamacpp_dir) and bool(self.model_manager.models)
        self.left_panel.update_button_states(can_load, is_running)

    def browse_llamacpp_directory(self):
        directory = QFileDialog.getExistingDirectory(self, "Select Llama.cpp Directory")
        if directory:
            self.llamacpp_dir = directory
            self.config_manager.save_config(self.llamacpp_dir, self.models_file)
            self.update_path_labels();
            self.update_button_states()

    def browse_models_file(self):
        file, _ = QFileDialog.getOpenFileName(self, "Select Models Command File", "", "Text Files (*.txt)")
        if file:
            self.models_file = file
            self.config_manager.save_config(self.llamacpp_dir, self.models_file)
            self.model_manager.set_models_file(file)
            self.populate_model_dropdown();
            self.update_path_labels()

    def _handle_startup_models_file(self):
        """Handle the case where no models file is configured or found.
        Returns the resolved models file path, or None to use config as-is."""
        models_file = self.config_manager.get_config('modelsfile')

        if not models_file:
            return self._show_first_run_dialog()
        elif not os.path.exists(models_file):
            return self._show_missing_file_dialog(models_file)

        return None

    def _show_first_run_dialog(self):
        """Dialog shown on first run when no models file is configured."""
        default_path = os.path.join(os.path.expanduser('~'), 'Documents', 'models.txt')
        template_exists = os.path.exists(default_path)

        if template_exists:
            msg = QMessageBox(self)
            msg.setWindowTitle('No Models File Configured')
            msg.setText(f'A models file already exists:\n{default_path}')
            msg.setInformativeText('Would you like to open it or create a new template?')
            open_btn = msg.addButton('Open Existing', QMessageBox.ButtonRole.AcceptRole)
            overwrite_btn = msg.addButton('Create Template', QMessageBox.ButtonRole.ActionRole)
            browse_btn = msg.addButton('Browse...', QMessageBox.ButtonRole.ActionRole)
            msg.setDefaultButton(open_btn)
            msg.exec()
            clicked = msg.clickedButton()
            if clicked == open_btn:
                self.config_manager.set_config('modelsfile', default_path)
                return default_path
            elif clicked == overwrite_btn:
                return self._create_and_set_template(default_path)
            elif clicked == browse_btn:
                return self._browse_and_set_models_file()
        else:
            msg = QMessageBox(self)
            msg.setWindowTitle('Welcome to Llama.cpp Model Launcher')
            msg.setText('No models file configured yet.')
            msg.setInformativeText('Would you like to create a default template or browse to your own file?')
            create_btn = msg.addButton('Create Template', QMessageBox.ButtonRole.AcceptRole)
            browse_btn = msg.addButton('Browse...', QMessageBox.ButtonRole.ActionRole)
            msg.setDefaultButton(create_btn)
            msg.exec()
            clicked = msg.clickedButton()
            if clicked == create_btn:
                return self._create_and_set_template(default_path)
            elif clicked == browse_btn:
                return self._browse_and_set_models_file()
        return None

    def _show_missing_file_dialog(self, missing_path):
        """Dialog shown when the configured models file no longer exists."""
        msg = QMessageBox(self)
        msg.setWindowTitle('Models File Not Found')
        msg.setText(f'The models file was not found:\n{missing_path}')
        msg.setInformativeText('Please browse to your models file.')
        browse_btn = msg.addButton('Browse...', QMessageBox.ButtonRole.AcceptRole)
        msg.addButton('Cancel', QMessageBox.ButtonRole.RejectRole)
        msg.setDefaultButton(browse_btn)
        msg.exec()
        if msg.clickedButton() == browse_btn:
            return self._browse_and_set_models_file()
        return None

    def _create_and_set_template(self, path):
        """Create a default template file and set it as the models file.
        Returns the created path, or None on failure."""
        directory = os.path.dirname(path)
        created_path = ModelManager.create_default_template(directory)
        if created_path:
            self.config_manager.set_config('modelsfile', created_path)
            return created_path
        else:
            QMessageBox.warning(self, 'Error', f'Could not create template file:\n{path}')
            return None

    def _browse_and_set_models_file(self):
        """Let the user browse to a models file and set it in config.
        Returns the selected path, or None if cancelled."""
        filepath, _ = QFileDialog.getOpenFileName(
            self, 'Select Models File', '', 'Text Files (*.txt);;All Files (*)'
        )
        if filepath:
            self.config_manager.set_config('modelsfile', filepath)
            return filepath
        return None

    def populate_model_dropdown(self, models_file=None):
        self.previous_model_index = -1
        if models_file is None:
            models_file = self.config_manager.get_config('modelsfile')
        if not models_file or not os.path.exists(models_file):
            return
        self.model_manager.models_file_path = models_file
        models = self.model_manager.load_models()
        model_names = list(models.keys())
        self.left_panel.populate_dropdown(model_names)
        self.update_button_states()
        if self.left_panel.model_dropdown.count() > 0:
            self.left_panel.set_dropdown_index(0);
            self.model_selected(0)
        else:
            self.model_selected(-1)
            self.current_model_env_vars = ""
            self.right_panel.set_env_vars("")
        return model_names

    def load_config(self):
        self.llamacpp_dir, self.models_file = self.config_manager.load_config()
        self.model_manager.set_models_file(self.models_file)
        self.update_path_labels()

    def update_path_labels(self):
        dir_valid = os.path.isdir(self.llamacpp_dir)
        models_valid = os.path.isfile(self.models_file)
        self.left_panel.update_path_labels(self.llamacpp_dir, self.models_file, dir_valid, models_valid)

    def closeEvent(self, event):
        if self.is_dirty:
            reply = QMessageBox.question(self, 'Unsaved Changes', "Save unsaved changes before exiting?",
                                         QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
                                         QMessageBox.StandardButton.Cancel)
            if reply == QMessageBox.StandardButton.Save:
                if not self.save_parameters():
                    # The save failed (e.g. duplicate name) — don't exit silently
                    # and lose the changes; ask again.
                    retry = QMessageBox.question(self, 'Save Failed',
                                                 "Saving failed. Discard changes and exit?",
                                                 QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
                                                 QMessageBox.StandardButton.Cancel)
                    if retry == QMessageBox.StandardButton.Cancel:
                        event.ignore()
                        return
                    self.right_panel.revert_strata_config_file()
            elif reply == QMessageBox.StandardButton.Cancel:
                event.ignore();
                return
            elif reply == QMessageBox.StandardButton.Discard:
                # Undo any provisional Strata config write made at launch —
                # the profile was never saved, so the file must go back too.
                self.right_panel.revert_strata_config_file()
        self.unload_model()
        # Stop the control endpoint before the window goes away, so a waiting HTTP request
        # gets a refused connection instead of hanging on a GUI that no longer exists.
        srv = getattr(self, 'control_server', None)
        if srv is not None:
            try:
                srv.shutdown()
                srv.server_close()
            except Exception:
                pass
            self.control_server = None
        event.accept()

    def get_server_address_from_command(self):
        host, port = 'localhost', '8080'
        params_from_editor = self.right_panel.get_parameters()
        params_dict = {p.key: p.value for p in params_from_editor}
        host = params_dict.get('--host', '127.0.0.1')
        if host == '127.0.0.1': host = 'localhost'
        port = params_dict.get('--port', '8080')
        return host, port

    def load_model(self, port_override=None, control=False):
        # port_override rewrites --port for THIS launch only; the editor and the saved entry
        # are untouched. The control endpoint uses it to put an entry registered on 8090/8091
        # onto the session's hot-swap port 8081.
        # control=True means the load was driven by the control endpoint (a model swap):
        # unattended, so no browser popup, no web UI, and no modal dialog — a dialog would
        # hang the GUI thread and the waiting HTTP request forever.
        self._control_suppress_browser = bool(control)
        self._control_abort_reason = ""
        self.wizard_last_loaded_vram = None  # Reset VRAM snapshot
        self.left_panel.show_output_view()
        # Reset counters for resource guard
        self.detected_cpu_usage_mib = 0.0
        self.detected_gpu_usage_mib = {}

        # Use per-model directory if set, otherwise fall back to global
        effective_dir = self.right_panel.get_llamacpp_dir() or self.llamacpp_dir
        if not effective_dir: self._load_abort(control, "Warning", "Set the Llama.cpp directory first."); return
        params_from_editor = self.right_panel.get_parameters()
        is_ninfer = is_ninfer_params(params_from_editor)
        is_strata = is_strata_params(params_from_editor)
        args_list = self.command_builder.build_args(params_from_editor, is_ninfer=is_ninfer,
                                                    is_strata=is_strata)
        if not args_list: self._load_abort(control, "Warning", "Command is empty."); return

        if control:
            # A swap never opens a browser tab; --open is the Strata popup flag.
            args_list = [a for a in args_list if a != '--open']
        if port_override:
            replaced = False
            for i, a in enumerate(args_list):
                if a == '--port' and i + 1 < len(args_list):
                    args_list[i + 1] = str(port_override)
                    replaced = True
                    break
            if not replaced:
                args_list.extend(['--port', str(port_override)])

        # Only auto-append --no-webui for Llama.cpp models (NInfer and Strata don't support it;
        # Strata's web app is always on, --open controls the browser popup instead)
        if not is_ninfer and not is_strata:
            if self.left_panel.webui_checkbox.isChecked():
                if '--no-webui' in args_list:
                    args_list.remove('--no-webui')
            elif '--no-webui' not in args_list:
                args_list.append('--no-webui')
        if control and not is_ninfer and not is_strata and '--no-webui' not in args_list:
            args_list.append('--no-webui')

        # --- Strata preflight (mirrors the run-iq3_s*.bat scripts) ---
        strata_port = None
        if is_strata:
            params_dict = {p.key: p.value for p in params_from_editor}
            config_path = params_dict.get('--config') or ''
            try:
                strata_port = int(port_override or params_dict.get('--port') or 8081)
            except ValueError:
                strata_port = 8081
            # Port conflict guard: the wrapper auto-restarts its engine, so a second
            # instance against a busy port leaves traces — refuse to start instead.
            if port_in_use(strata_port):
                self._load_abort(control, "Port Already in Use",
                                 f"Something is already listening on port {strata_port}.\n\n"
                                 "Strata (or another server) is probably still running — stop it first "
                                 "(the launcher's Stop button does a full Strata stop), then try again.")
                return
            # Greedy profile: the greedy JSON is normally generated from the live
            # config by make-greedy-config.py (sits next to the config). The config
            # editor now lets you edit the greedy file directly, so regenerate ONLY
            # when the file is missing — never overwrite your saved edits.
            if 'greedy' in os.path.basename(config_path).lower() and not os.path.exists(config_path):
                ok, msg = regenerate_greedy_config(args_list[0], config_path)
                if not ok:
                    self._load_abort(control, "Strata Launch Aborted",
                                     f"Greedy config file is missing and could not be regenerated:\n\n{msg}")
                    return
                self._pending_strata_note = ("[STRATA] Greedy config missing - regenerated from live: "
                                             + (msg.splitlines()[-1] if msg else config_path))
            else:
                self._pending_strata_note = ""
            # Unsaved Strata config edits are LIVE at launch (same as llama.cpp
            # parameters launching from the editor, not from models.txt): write
            # the editor state to the config file before starting the server.
            if self.right_panel.strata_config_is_dirty():
                ok, err = self._write_strata_config_for_launch()
                if not ok:
                    self._load_abort(control, "Strata Launch Aborted",
                                     f"Could not write the unsaved config changes to the config file:\n\n{err}")
                    return
                note = ("[STRATA] Unsaved config edits written to "
                        + str(self.right_panel.strata_config_path())
                        + " (previous file kept as .bak)")
                self._pending_strata_note = (self._pending_strata_note + "\n" + note) if self._pending_strata_note else note

        # Display string for the log (properly quoted for the platform)
        command_str = subprocess.list2cmdline(args_list) if IS_WINDOWS else shlex.join(args_list)

        # --- FIX: Reset KV capture list for new run ---
        self.captured_kv_entries = []
        self.output_buffer = ""
        self.output_carry = ""

        log_msg = f"Working Dir: {effective_dir}\nExecuting Command: {command_str}\n\n" + "=" * 80 + "\n"
        if not self.wizard_generator: self.left_panel.clear_output();
        self.left_panel.append_output(log_msg)
        print(f"\n[DIAGNOSTICS] LAUNCHING SERVER\n[DIAGNOSTICS] > {command_str}\n")
        self.process = QProcess()
        self._stdout_decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
        self.process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.process.readyReadStandardOutput.connect(self.handle_stdout)
        self.process.finished.connect(self.process_finished)
        self.process.errorOccurred.connect(self._on_process_error)
        self.process.setWorkingDirectory(effective_dir)

        # Build the process environment (system env + any per-model KEY=value overrides)
        # on BOTH platforms. Previously env vars were only applied on Windows, by writing
        # them as raw 'set' lines into a .bat file — that silently did nothing on
        # macOS/Linux, and injecting unsanitized user text into batch-file syntax was
        # also a command-injection risk (a shared models.txt could smuggle extra shell
        # commands via a crafted env: line). Using QProcessEnvironment passes each
        # KEY=value as a real environment variable instead of interpreted shell text.
        env_vars_text = self.right_panel.get_env_vars()
        invalid_env_lines = []
        process_env = QProcessEnvironment.systemEnvironment()
        for key, value in self._parse_env_vars_text(env_vars_text, invalid_env_lines):
            process_env.insert(key, value)
        if invalid_env_lines:
            self.left_panel.append_output(
                "[WARNING] Ignored invalid environment variable line(s): " +
                ", ".join(invalid_env_lines)
            )
        self.process.setProcessEnvironment(process_env)

        # Start the server directly with QProcess on ALL platforms.
        # QProcess performs its own argument quoting for CreateProcess (Windows)
        # and execvp (POSIX), so shell metacharacters in model paths or
        # parameter values can never be interpreted by a shell (the old .bat
        # round-trip on Windows was a residual injection vector).
        if is_strata:
            # Strata uses 2 MB large pages: enable the privileges in this token so
            # the engine inherits them (no elevation needed once grant-large-pages.ps1
            # has assigned the rights to the account). Failure just falls back to 4 KB pages.
            priv_results = enable_large_page_privileges()
            if priv_results.get('SeLockMemoryPrivilege'):
                self.left_panel.append_output("[STRATA] Large pages: SeLockMemoryPrivilege enabled (engine will use 2 MB pages).")
            else:
                self.left_panel.append_output(
                    "[STRATA] WARNING: SeLockMemoryPrivilege not enabled — Strata falls back to 4 KB pages (slower).\n"
                    "[STRATA] Run grant-large-pages.ps1 once as administrator, then log off/on, to fix this.")
            note = getattr(self, '_pending_strata_note', '')
            if note:
                self.left_panel.append_output(note)
            self._loaded_is_strata = True
            self._loaded_port = strata_port
        else:
            self._loaded_is_strata = False
            self._loaded_port = None
        self._loaded_is_llama = not is_ninfer and not is_strata
        # /status must report the port this launch really uses (after any control
        # port_override), not the editor's --port, which can differ or default to 8080.
        self._launched_port = None
        for i, a in enumerate(args_list):
            if a == '--port' and i + 1 < len(args_list):
                try:
                    self._launched_port = int(args_list[i + 1])
                except ValueError:
                    pass
                break
        if self._launched_port is None and not is_ninfer and not is_strata:
            self._launched_port = 8080  # llama-server's default port
        # What is ACTUALLY running, not what the dropdown is showing: the user can select a
        # different entry while a model is loaded, and the control endpoint must not report
        # that as the loaded one.
        self._loaded_entry = self.left_panel.model_dropdown.currentText()
        # Config fingerprint for the control endpoint's /reload: hash + parsed copy of the
        # JSON config the engine will read, so a later reload can tell "edited on disk"
        # from "nothing changed" instead of restarting blindly.
        self._loaded_port_override = port_override
        self._loaded_config_path = ''
        self._loaded_config_hash = ''
        self._loaded_config_snapshot = None
        if is_strata:
            cp = {p.key: p.value for p in params_from_editor}.get('--config') or ''
            self._loaded_config_path, self._loaded_config_hash, self._loaded_config_snapshot = \
                self._config_fingerprint(cp)
        # Set LOADING before start(): FailedToStart is delivered synchronously
        # inside start(), and the error handler must not be overwritten by a
        # later status change.
        self._set_server_status(ServerStatus.LOADING)
        self.process.start(self._resolve_program(args_list[0], effective_dir), args_list[1:])
        self.update_button_states()

    @staticmethod
    def _resolve_program(program: str, work_dir: str) -> str:
        """Resolve a (possibly bare) executable name to an absolute path before
        handing it to QProcess.start().

        QProcess resolves a relative program against the launcher's own current
        directory, NOT the child's workingDirectory — so bare names like
        'llama-server.exe' used to fail silently (FailedToStart, no output, no
        finished signal, status stuck on 'Loading...'). The old .bat round-trip
        resolved them via the working directory; we now do it explicitly:
        try the server directory first, then PATH.
        """
        if not program or os.path.isabs(program):
            return program
        if work_dir:
            candidate = os.path.join(work_dir, program)
            if not os.path.exists(candidate) and IS_WINDOWS and not candidate.lower().endswith('.exe'):
                candidate += '.exe'
            if os.path.exists(candidate):
                return candidate
        found = shutil.which(program)
        return found or program

    def _on_process_error(self, error):
        """QProcess.start() failed (program not found, bad working directory,
        ...). Qt emits no finished signal in this case, so without this the
        status would sit on 'Loading...' forever with no output."""
        name = getattr(error, 'name', str(error))
        if error == QProcess.ProcessError.FailedToStart:
            program = self.process.program() if self.process else '?'
            self.left_panel.append_output(
                f"\n[ERROR] Failed to start process: {program}\n"
                "The executable was not found. Check the Llama.cpp directory "
                "(global or per-model) and the command's executable name.")
            self.log_diagnostic(f"[DIAGNOSTICS] QProcess FailedToStart for '{program}'")
            self._set_server_status(ServerStatus.ERROR)
            self.process = None
            self.update_button_states()
        else:
            self.log_diagnostic(f"[DIAGNOSTICS] QProcess errorOccurred: {name}")

    @staticmethod
    def _parse_env_vars_text(env_vars_text, invalid_lines=None):
        """Parses the per-model 'Environment Variables' textbox into (key, value) pairs.

        Accepts lines of the form KEY=value, optionally prefixed with 'set ' (in case
        a user pastes a Windows-style line). Rejects/flags keys that aren't valid
        environment variable identifiers, as defense-in-depth against stray shell
        metacharacters ending up anywhere near process launch.
        """
        pairs = []
        if not env_vars_text:
            return pairs
        env_key_pattern = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')
        for raw_line in env_vars_text.split('\n'):
            env_line = raw_line.strip()
            if not env_line or '=' not in env_line:
                continue
            if env_line.lower().startswith('set '):
                env_line = env_line[4:].strip()
            key, _, value = env_line.partition('=')
            key = key.strip()
            value = value.strip()
            if not env_key_pattern.match(key):
                if invalid_lines is not None:
                    invalid_lines.append(raw_line.strip())
                continue
            pairs.append((key, value))
        return pairs

    def flush_output_buffer(self):
        if not self.output_buffer:
            self.output_update_timer.stop()
            return

        text_to_append = self.output_buffer
        self.output_buffer = ""

        # Keep any trailing incomplete line (a log line split across two flushes)
        # so the regex checks below see it whole.
        last_nl = text_to_append.rfind('\n')
        if last_nl == -1:
            self.output_carry = text_to_append
            return  # only a partial line so far; it completes on the next flush
        self.output_carry = text_to_append[last_nl + 1:]
        text_to_append = text_to_append[:last_nl + 1]

        # Only show raw output if we are NOT running the wizard
        if self.wizard_generator is None and not self.wizard_is_benchmarking:
            self.left_panel.append_output(text_to_append)

        if self.wizard_is_benchmarking and self.wizard_current_is_viability_check == "ngl_testing":
            if self.soft_failure_regex.search(text_to_append):
                self.log_diagnostic("[DIAGNOSTICS] Soft failure artifact detected. Flagging for failure.")
                self.left_panel.append_output("[WIZARD] **Detected unstable server signature (soft failure).**")
                self.wizard_saw_soft_failure_artifact = True

        if self.wizard_is_benchmarking and not self.wizard_current_is_viability_check and len(self.wizard_tps_results) < 3:
            matches = self.tps_regex.findall(text_to_append)
            for match in matches:
                try:
                    tps_value = float(match)
                    if tps_value > 5000:
                        self.log_diagnostic(f"[DIAGNOSTICS] Discarding unrealistic TPS value: {tps_value}")
                        continue
                    self.wizard_tps_results.append(tps_value)
                    log_msg = f"[WIZARD] Found TPS value: {tps_value:.2f}. ({len(self.wizard_tps_results)}/3)"
                    self.left_panel.append_output(log_msg)
                    self.log_diagnostic(f"[DIAGNOSTICS] Regex matched: {tps_value:.2f} t/s.")

                    if len(self.wizard_tps_results) >= 3:
                        if self.benchmark_timeout_timer and self.benchmark_timeout_timer.isActive():
                            self.benchmark_timeout_timer.stop()
                        self.left_panel.append_output("[WIZARD] Collected 3 TPS values. Finalizing benchmark.")
                        self.log_diagnostic("[DIAGNOSTICS] Collected 3/3 TPS values. Calculating average.")
                        avg_tps = sum(self.wizard_tps_results) / len(self.wizard_tps_results)
                        result = {'success': True, 'avg_tps': avg_tps, 'error': ''}
                        current_params_list = [p._asdict() for p in self.right_panel.get_parameters()]
                        result['params_used'] = dict(current_params_list)
                        self._handle_benchmark_result(result)
                        break
                except (ValueError, IndexError):
                    pass

        if self.wizard_awaiting_idle_signal and self.idle_regex.search(text_to_append):
            self.log_diagnostic("[DIAGNOSTICS] Stability check passed ('all slots are idle' detected). Unloading.")

            # --- VRAM TELEMETRY (Moved to Idle State) ---
            if self.wizard_is_benchmarking:
                try:
                    analyzer = SystemAnalyzer()
                    self.wizard_last_loaded_vram = analyzer.get_live_vram_usage()
                    if self.wizard_last_loaded_vram and self.left_panel:
                        # Log the raw data for transparency (Physical ID aware)
                        p_id = getattr(self.wizard, 'primary_gpu_id', 0)

                        # Resolve Logical -> Physical (Naive scan match)
                        # We don't have the full GPU list handy here easily without querying wizard state deep,
                        # but we can check if wizard has the mapping.
                        lookup_id = p_id
                        if hasattr(self.wizard, 'analysis') and 'gpus' in self.wizard.analysis:
                             target_gpu = next((g for g in self.wizard.analysis['gpus'] if g['id'] == p_id), None)
                             if target_gpu and 'nvml_id' in target_gpu: lookup_id = target_gpu['nvml_id']

                        if lookup_id in self.wizard_last_loaded_vram:
                            info = self.wizard_last_loaded_vram[lookup_id]
                            free_mb = (info['total_gb'] - info['used_gb']) * 1024
                            self.left_panel.append_output(f"[WIZARD] Captured Resting VRAM: {free_mb:.2f} MiB free on Physical GPU {lookup_id} (Logical {p_id})")

                        # Step 5: Log ALL GPUs' free VRAM, not just primary
                        if self.wizard_last_loaded_vram:
                            all_gpu_parts = []
                            for gid, info in self.wizard_last_loaded_vram.items():
                                free_mb = (info['total_gb'] - info['used_gb']) * 1024
                                all_gpu_parts.append(f"GPU {gid}: {free_mb:.0f} MiB free")
                            self.left_panel.append_output(f"[WIZARD] All GPUs: {' | '.join(all_gpu_parts)}")

                    # --- Capture Resource Probe Data (Active State) ---
                    if self.wizard_current_is_viability_check == "resource_probe":
                        ram_free = analyzer.get_live_ram_usage()
                        self.wizard_resource_probe_result = {
                            'success': True, 
                            'vram': self.wizard_last_loaded_vram, 
                            'ram_free_gb': ram_free
                        }
                        self.log_diagnostic("[DIAGNOSTICS] Resource Probe: Stats captured during idle state.")
                    # --------------------------------------------------

                except Exception as e:
                    self.log_diagnostic(f"[DIAGNOSTICS] VRAM Capture failed: {e}")
                    if self.wizard_current_is_viability_check == "resource_probe":
                        self.wizard_resource_probe_result = {'success': False, 'error': str(e)}
            # --------------------------------------------

            self.wizard_awaiting_idle_signal = False
            self.wizard_idle_signal_received = True
            self.unload_model()

        is_loading = "Loading..." in self.left_panel.status_label.text()
        # Strata's serve wrapper prints "ready: http://127.0.0.1:<port>/v1 ..." once the
        # engine has loaded the model and the API is answering — its load-complete signal.
        strata_ready = bool(getattr(self, '_loaded_is_strata', False) and
                            re.search(r'^ready: https?://', text_to_append,
                                      re.IGNORECASE | re.MULTILINE))
        if is_loading and ("model loaded" in text_to_append.lower() or strata_ready):
            self._set_server_status(ServerStatus.LOADED)
            log_msg = "\n[INFO] Model is fully loaded."
            self.left_panel.append_output(log_msg)
            self.log_diagnostic("[DIAGNOSTICS] Detected load-complete signal.")

            # --- POST-LOAD CARD SYNC HOOK ---
            # Fire-and-forget call to Swap-Model.ps1 -Action SelfHeal so the DSH local card
            # follows the engine even when the switch was done via the GUI (not Route).
            # Skipped during wizard benchmarking (loads/unloads repeatedly).
            if not getattr(self, 'wizard_is_benchmarking', False):
                try:
                    import configparser
                    cfg = configparser.ConfigParser(interpolation=None)
                    cfg.read(self.config_file, encoding='utf-8')
                    hook_script = cfg.get('Hooks', 'post_load_hook', fallback='')
                    if hook_script and os.path.exists(hook_script):
                        entry_name = self._loaded_entry or ''
                        port = self._launched_port or self._loaded_port or 0
                        ok = QProcess.startDetached('pwsh', [
                            '-NoProfile', '-WindowStyle', 'Hidden', '-ExecutionPolicy', 'Bypass',
                            '-File', hook_script,
                            '-Action', 'SelfHeal',
                            '-Entry', entry_name,
                            '-Port', str(port)
                        ])
                        if ok:
                            self.log_diagnostic(f"[DIAGNOSTICS] Post-load card sync hook fired for '{entry_name}' on port {port}")
                            self.left_panel.append_output(f"\n[INFO] Card sync hook fired for '{entry_name}'")
                        else:
                            self.log_diagnostic(f"[DIAGNOSTICS] Post-load hook startDetached returned False")
                except Exception as e:
                    self.log_diagnostic(f"[DIAGNOSTICS] Post-load hook failed: {e}")



            # --- LIVE RESOURCE GUARD (Post-Load) ---
            # Active ONLY if user checked "Ensure Safe Resource Overhead" (or default True)
            if self.wizard_is_benchmarking and getattr(self.wizard, 'ensure_safe_overhead', True):
                try:
                    analyzer = SystemAnalyzer()
                    live_ram_gb = analyzer.get_live_ram_usage()
                    # 1.0 GB Safety Floor. We check > 0.0 to skip if psutil is missing (returns 0.0)
                    if 0.0 < live_ram_gb < 1.0:
                         self.left_panel.append_output(f"\n[RESOURCE GUARD] Post-load check failed: Only {live_ram_gb:.2f} GB RAM free (Limit: 1.0 GB). Aborting.")
                         self.log_diagnostic(f"[DIAGNOSTICS] Post-load Resource Guard triggered. RAM: {live_ram_gb:.2f} GB")
                         self.wizard_error_details = {
                            'type': 'resource_guard',
                            'resource': 'ram',
                            'detected_mib': (live_ram_gb * 1024),
                            'limit_mib': 1024
                         }
                         self.unload_model()
                         return
                except Exception as e:
                    self.log_diagnostic(f"[DIAGNOSTICS] Resource check failed: {e}")
            # ---------------------------------------

            if self.wizard_is_benchmarking and self.wizard_current_is_viability_check == "ngl_testing":
                self._run_inference_stability_test()
            elif self.wizard_is_benchmarking and self.wizard_current_is_viability_check == "resource_probe":
                self.log_diagnostic("[DIAGNOSTICS] Resource Probe: Model loaded. Starting inference to heat up memory...")
                self._run_inference_stability_test()
            elif self.wizard_is_benchmarking and self.wizard_current_is_viability_check != "kv_probe":
                self.log_diagnostic("[DIAGNOSTICS] Calling _continue_wizard_benchmark().")
                self._continue_wizard_benchmark()
            elif not self._control_suppress_browser and self.left_panel.open_on_load_checkbox.isChecked():
                try:
                    host, port = self.get_server_address_from_command()
                    url_to_open = f'http://{host}:{port}/'
                    webbrowser.open(url_to_open)
                    self.left_panel.open_on_load_checkbox.setChecked(False)
                except Exception as e:
                    self.left_panel.append_output(f"\n--- Could not open web browser: {e} ---")

    def _run_inference_stability_test(self):
        if self.wizard_awaiting_idle_signal: return
        self.left_panel.append_output("[WIZARD] Model loaded. Performing inference stability test...")
        self.log_diagnostic("[DIAGNOSTICS] Starting StabilityRequestWorker thread.")
        self.wizard_awaiting_idle_signal = True
        self.stability_thread = QThread()
        self.stability_worker = StabilityRequestWorker(self.wizard)
        self.stability_worker.moveToThread(self.stability_thread)
        self.stability_thread.started.connect(self.stability_worker.run)
        self.stability_worker.finished.connect(self.stability_thread.quit)
        self.stability_worker.finished.connect(self.stability_worker.deleteLater)
        self.stability_thread.finished.connect(self.stability_thread.deleteLater)
        self.stability_thread.start()

    def unload_model(self):
        launched_tree = {}
        if self.process:
            state = self.process.state()
            pid = self.process.processId()
            self.log_diagnostic(f"[DIAGNOSTICS] Unload requested. Process state={state}, PID={pid}")
            if state != QProcess.ProcessState.NotRunning:
                # Record the launched tree BEFORE killing it: the Strata full stop may
                # then clean up only these processes, never unrelated ones.
                launched_tree = snapshot_process_tree(pid)
                created = launched_tree.get(pid)  # PID-reuse guard for the kill below
                if IS_WINDOWS:
                    self.log_diagnostic("[DIAGNOSTICS] Unloading model via taskkill.")
                    kill_process_tree(pid, create_time=created)
                else:
                    self.log_diagnostic(f"[DIAGNOSTICS] Unloading model: SIGTERM to the process tree (PID {pid}), SIGKILL after 5 s.")
                    kill_process_tree(pid, create_time=created)
                    self.process.kill()
                    self.process.waitForFinished(3000)

        # Full Strata stop (mirrors STOP-STRATA.bat): the serve wrapper auto-restarts
        # its engine, so killing the tree alone can leave strata.exe / strata-vision.exe
        # behind holding the port — clean up THIS launch's leftovers and wait for the port.
        if getattr(self, '_loaded_is_strata', False):
            port = self._loaded_port or 8081
            self.left_panel.append_output(
                f"[STRATA] Full stop: cleaning up this launch's processes and waiting for port {port} to free...")
            ok = strata_full_stop(port, log=self.left_panel.append_output,
                                  pump=QApplication.processEvents, known_pids=launched_tree)
            if ok:
                self.left_panel.append_output(f"[STRATA] Port {port} is free — Strata fully stopped.")
            else:
                self.left_panel.append_output(
                    f"[STRATA] WARNING: port {port} is still busy after the full stop. "
                    "Run STOP-STRATA.bat in the Strata folder to clear it.")
            self._loaded_is_strata = False
            self._loaded_port = None
        # Whatever was loaded is gone now; the control endpoint must stop reporting it as the
        # running engine (it did, after every unload, until this line existed).
        self._loaded_entry = None

    def _wait_for_process_exit(self, timeout_s=15):
        """After unload_model(): wait until Qt has seen the old engine exit.

        On Windows unload_model() returns right after taskkill, before the finished signal
        is delivered. Replacing self.process at that point makes the late signal clear the
        NEW process (and races the old one for the port). Returns False on timeout."""
        deadline = time.monotonic() + timeout_s
        while self.process is not None and self.process.state() != QProcess.ProcessState.NotRunning:
            if time.monotonic() >= deadline:
                return False
            QApplication.processEvents()
            time.sleep(0.02)
        return True

    # --- local control endpoint (see core/control_server.py) -------------------
    # Every slot runs on the GUI thread and must answer with control_bridge.set_result(req_id, ...);
    # req_id is the first signal argument and ties the answer to its own HTTP request.
    # None of them may open a modal dialog: a dialog blocks the GUI thread and hangs the
    # waiting HTTP request, which is exactly what a headless swap cannot recover from.

    def _load_abort(self, control, title, message):
        """Abort a load. For the user this is a modal dialog; for a control-driven swap it
        is a log line plus a reason the HTTP response can carry — a dialog would hang the
        GUI thread and the waiting request forever."""
        if control:
            self._control_abort_reason = message
            self.left_panel.append_output(f"[CONTROL] Load aborted: {message}")
        else:
            QMessageBox.warning(self, title, message)

    @staticmethod
    def _config_fingerprint(path):
        """(path, sha256, parsed dict) for a config file; ('', '', None) when missing/unreadable.

        The bytes are read ONCE and both the hash and the parsed copy come from that same
        read, so an editor saving between two reads cannot produce a hash/snapshot pair that
        never corresponded to one file state."""
        if not path or not os.path.exists(path):
            return '', '', None
        try:
            with open(path, 'rb') as f:
                raw = f.read()
        except Exception:
            return path, '', None
        h = hashlib.sha256(raw).hexdigest()
        try:
            snap = json.loads(raw.decode('utf-8-sig'))
        except Exception:
            snap = None
        if not isinstance(snap, dict):
            snap = None
        return path, h, snap

    @staticmethod
    def _config_diff(old, new):
        """Top-level keys and engine args that moved between two parsed configs."""
        from collections import Counter
        diff = {}
        old = old if isinstance(old, dict) else {}
        new = new if isinstance(new, dict) else {}
        for k in sorted(set(old) | set(new)):
            if k == 'args':
                continue
            ov, nv = old.get(k, '<missing>'), new.get(k, '<missing>')
            if ov != nv:
                diff[k] = {'old': ov, 'new': nv}
        oa, na = old.get('args', []), new.get('args', [])
        if not (isinstance(oa, list) and isinstance(na, list)):
            # A type change (list <-> scalar/dict/None) is itself a change; do not hide it.
            if oa != na:
                diff['args'] = {'old': oa, 'new': na}
            return diff
        oa = [str(t) for t in oa]
        na = [str(t) for t in na]
        # Multiset diff: duplicates and order both matter for a command line.
        oc, nc = Counter(oa), Counter(na)
        added = list((nc - oc).elements())
        removed = list((oc - nc).elements())
        if added or removed:
            diff['args'] = {'added': added, 'removed': removed}
        elif oa != na:
            diff['args'] = {'reordered': True}
        return diff

    def _ctl_reload(self, req_id, entry, force, port=0):
        """POST /reload: restart an entry only when its config actually changed on disk.

        The agent edits the JSON on disk (not through the launcher), so the fingerprint
        recorded at load time is compared against the file as it is NOW. Unchanged (and no
        force) -> report and touch nothing. Changed (or force) -> stop, relaunch on the
        same port, and report what moved.
        """
        # The busy check sits OUTSIDE the try/finally: a refused second reload must not
        # clear the flag of the reload that is still running.
        if getattr(self, '_ctl_reload_busy', False):
            return self.control_bridge.set_result(req_id, {"ok": False, "error": "a reload is already in progress"})
        self._ctl_reload_busy = True
        try:
            name = (entry or '').strip() or self._loaded_entry
            if not name:
                return self.control_bridge.set_result(req_id, {"ok": False, "error": "nothing is loaded and no entry given"})
            cmd = self.model_manager.models.get(name, '')
            if not cmd:
                return self.control_bridge.set_result(req_id, {"ok": False, "error": f"entry '{name}' is not in the models file"})
            dd = self.left_panel.model_dropdown
            index = dd.findText(name)
            if index < 0:
                return self.control_bridge.set_result(req_id, {"ok": False, "error": f"entry '{name}' is not in the dropdown"})
            params = {p.key: p.value for p in CommandBuilder.parse(cmd)}
            cfg = params.get('--config') or ''
            new_path, new_hash, new_snap = self._config_fingerprint(cfg)
            same_entry = (name == self._loaded_entry)
            if cfg and same_entry:
                # Snapshots only decide when BOTH parsed; the hash decides otherwise (a
                # malformed-but-unchanged file must not look like a change).
                snap_differs = (new_snap is not None and self._loaded_config_snapshot is not None
                                and new_snap != self._loaded_config_snapshot)
                changed = bool(force) or (new_hash != self._loaded_config_hash) or snap_differs
            elif cfg:
                changed = True   # a different entry is always a fresh boot
            else:
                changed = bool(force)   # no config file: only an explicit force reloads
            try:
                target_port = int(port) if port else (self._loaded_port_override or 0)
            except (TypeError, ValueError):
                target_port = self._loaded_port_override or 0
            diff = self._config_diff(self._loaded_config_snapshot, new_snap) if (changed and same_entry) else {}
            if not changed:
                self.control_bridge.set_result(req_id, {
                    "ok": True, "restarted": False, "changed": False, "entry": name,
                    "port": target_port, "message": "config on disk is unchanged - nothing restarted"})
                return
            # Same rule as /start: never discard the user's unsaved edits, and never let the
            # "Unsaved Changes" dialog open during an unattended request.
            if self.is_dirty:
                return self.control_bridge.set_result(req_id, {
                    "ok": False, "error": "the parameter editor has unsaved changes — save or reset them in the launcher first"})
            # Preflight BEFORE stopping anything: the common reload failure is a dead
            # server directory, and an abort after the stop would leave no engine at all.
            pre_dir = self.right_panel.get_llamacpp_dir() or self.llamacpp_dir
            if not pre_dir:
                return self.control_bridge.set_result(req_id, {"ok": False, "error": "Set the Llama.cpp directory first."})
            # The agent edits the JSON on disk; the editor panel may still show the older
            # content. Reload the panel FROM DISK first so the provisional launch write
            # cannot clobber the edit the reload is supposed to pick up.
            if cfg and os.path.exists(cfg):
                panel = getattr(self.right_panel, 'strata_panel', None)
                if panel is not None:
                    panel.load(cfg)
                    self.right_panel.clear_dirty_state()
            if self.process is not None and self.process.state() != QProcess.ProcessState.NotRunning:
                self.unload_model()
                if not self._wait_for_process_exit():
                    return self.control_bridge.set_result(req_id, 
                        {"ok": False, "error": "the previous engine did not stop; not starting a second one"})
            dd.setCurrentIndex(index)
            self.load_model(port_override=target_port or None, control=True)
            running = self.process is not None and self.process.state() != QProcess.ProcessState.NotRunning
            if running:
                # Re-baseline the fingerprint so a follow-up no-op reload stays a no-op.
                self._loaded_config_path, self._loaded_config_hash, self._loaded_config_snapshot = \
                    new_path, new_hash, new_snap
            payload = {"ok": running, "restarted": running, "changed": changed,
                       "entry": name, "port": target_port, "diff": diff}
            if not running and not self._control_abort_reason:
                payload["error"] = "the engine did not start - read the launcher's output panel"
            elif not running:
                payload["error"] = self._control_abort_reason
            self.control_bridge.set_result(req_id, payload)
        except Exception as exc:
            self.control_bridge.set_result(req_id, {"ok": False, "error": str(exc)})
        finally:
            self._ctl_reload_busy = False

    def _control_port(self):
        try:
            # interpolation=None (via ConfigManager): a '%' anywhere must not break this
            cp = self.config_manager._read_existing()
            raw = cp.get('Control', 'port', fallback='')
            return int(raw) if raw else DEFAULT_CONTROL_PORT
        except Exception:
            return DEFAULT_CONTROL_PORT

    # Web-UI choices live in their own file, not config.ini (older builds' save_config
    # rewrote config.ini from scratch, wiping anything else stored there).
    def _ui_options_path(self):
        return os.path.join(os.path.dirname(os.path.abspath(self.config_file)), 'ui_options.json')

    def _load_ui_options(self):
        import json
        try:
            path = self._ui_options_path()
            if not os.path.exists(path):
                return
            with open(path, 'r', encoding='utf-8') as f:
                opts = json.load(f)
            self.left_panel.webui_checkbox.setChecked(bool(opts.get('enable_webui', False)))
            self.left_panel.open_on_load_checkbox.setChecked(bool(opts.get('auto_open_webui', False)))
        except Exception:
            pass

    def _save_ui_option(self, key, value):
        import json
        try:
            path = self._ui_options_path()
            opts = {}
            if os.path.exists(path):
                with open(path, 'r', encoding='utf-8') as f:
                    opts = json.load(f)
            opts[key] = bool(value)
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(opts, f, indent=2)
        except Exception:
            pass

    def _engine_is_ready(self, port):
        """True when the running engine has finished loading, for /status.

        An open port is not enough for llama-server: it listens before it loads the model.
        The load-complete log line is the normal signal; /health (200 only once the model is
        ready) covers a llama-server whose log is turned down. Other engines open their port
        when they are ready."""
        if self._server_status == ServerStatus.LOADED:
            return True
        if not port or not port_in_use(int(port)):
            return False
        return http_health_ok(int(port)) if self._loaded_is_llama else True

    def _ctl_status(self, req_id):
        payload = {"ok": True, "status": "unloaded", "entry": "", "port": None, "pid": 0,
                   "entries": [], "lastLog": []}
        try:
            dd = self.left_panel.model_dropdown
            payload["entries"] = [dd.itemText(i) for i in range(dd.count())]
            # `entry` is what is RUNNING; `selected` is what the dropdown shows. They differ
            # whenever the user browses entries while a model is loaded, and a caller that
            # conflates them will believe the wrong engine is serving the port.
            payload["entry"] = self._loaded_entry or ""
            payload["selected"] = dd.currentText()
            if self.process is not None and self.process.state() != QProcess.ProcessState.NotRunning:
                payload["pid"] = int(self.process.processId())
                payload["port"] = self._loaded_port
                payload["status"] = "loading"
                if payload["port"] is None:
                    # llama.cpp loads do not track _loaded_port; use the port the engine
                    # was actually launched on (after any control port override), not the
                    # editor's --port, so a custom-port load reports the right port and
                    # reaches "loaded".
                    payload["port"] = getattr(self, '_launched_port', None)
                if self._engine_is_ready(payload["port"]):
                    payload["status"] = "loaded"
            try:
                payload["lastLog"] = self.left_panel.output_viewer.toPlainText().splitlines()[-20:]
            except Exception:
                payload["lastLog"] = []
        except Exception as exc:
            payload = {"ok": False, "error": str(exc)}
        self.control_bridge.set_result(req_id, payload)

    def _ctl_stop(self, req_id):
        try:
            self.unload_model()
            self.control_bridge.set_result(req_id, {"ok": True, "status": "unloaded"})
        except Exception as exc:
            self.control_bridge.set_result(req_id, {"ok": False, "error": str(exc)})

    # Processes _free_port may kill besides the executables of the models file's own entries:
    # the engines this launcher knows and the Python that runs the Strata serve wrapper.
    _KNOWN_ENGINE_IMAGES = frozenset({
        'llama-server.exe', 'llama-server', 'ninfer-serve.exe', 'ninfer-serve',
        'strata.exe', 'strata', 'strata-vision.exe', 'strata-vision',
        'python.exe', 'pythonw.exe', 'python', 'python3',
    })

    def _engine_image_names(self):
        """Lower-case file names of every executable the models file can start, plus the
        known engine names. Only processes with one of these names are ever killed to free
        a port."""
        names = set(self._KNOWN_ENGINE_IMAGES)
        for cmd in self.model_manager.models.values():
            try:
                parts = CommandBuilder.parse(cmd)
            except Exception:
                continue
            if parts and parts[0].key == 'Executable' and parts[0].value:
                exe = os.path.basename(parts[0].value.replace('\\', '/')).lower()
                names.add(exe)
                if IS_WINDOWS and not exe.endswith('.exe'):
                    names.add(exe + '.exe')
        return names

    def _free_port(self, port):
        """Stop the engine that listens on `port` when the launcher does not own it.

        A swap driven from the CLI (Swap-Model.ps1) starts the incumbent outside this window,
        so self.process is None and unload_model() would free nothing. The launcher may run
        elevated, so it can kill a process it did not spawn; this is the only way a
        launcher-owned swap can take over a script-owned engine.

        Only a listener whose executable is a known engine (see _engine_image_names) is
        killed. Anything else on the port (a database, RDP, another app's server, a process
        whose name cannot be read) is left alone and the swap is refused, so the control
        endpoint can never be used to kill an arbitrary process. Sets self._free_port_error.
        """
        self._free_port_error = ''
        if not port or not port_in_use(int(port)):
            return True
        allowed = self._engine_image_names()
        pids = find_listening_pids(int(port))
        if not pids:
            self._free_port_error = f"could not find the process listening on port {port}"
            return False
        refused = []
        for pid in pids:
            created = process_create_time(pid)  # identity at the moment it was judged
            name = process_image_name(pid)
            if name and name in allowed:
                self.left_panel.append_output(
                    f"[CONTROL] Port {port} is held by {name} (PID {pid}) - stopping it for the swap.")
                # create_time: never kill a different process that reused the PID meanwhile
                kill_process_tree(pid, create_time=created)
            else:
                refused.append(f"{name or 'unknown process'} (PID {pid})")
        if refused:
            self._free_port_error = (f"port {port} is held by {', '.join(refused)}, which is not a "
                                     "model engine - not killing it")
            self.left_panel.append_output(f"[CONTROL] {self._free_port_error}")
            return False
        deadline = time.time() + 30
        while port_in_use(int(port)) and time.time() < deadline:
            # Short slices keep the window responsive during the (up to 30 s) wait.
            for _ in range(5):
                QApplication.processEvents()
                time.sleep(0.1)
        if port_in_use(int(port)):
            self._free_port_error = f"port {port} is still busy after stopping the previous engine"
            return False
        return True

    def _ctl_start(self, req_id, entry, port):
        try:
            dd = self.left_panel.model_dropdown
            index = dd.findText(entry)
            if index < 0:
                return self.control_bridge.set_result(req_id, {
                    "ok": False, "error": f"no entry named '{entry}'",
                    "entries": [dd.itemText(i) for i in range(dd.count())]})
            # A control-driven swap never edits parameters, but the user might have. Refuse
            # rather than silently discarding their work.
            if self.is_dirty:
                return self.control_bridge.set_result(req_id, {
                    "ok": False, "error": "the parameter editor has unsaved changes — save or reset them in the launcher first"})
            # Free the port first: load_model() raises a modal dialog on a busy port, and a
            # dialog on the GUI thread would hang this request forever.
            if self.process is not None and self.process.state() != QProcess.ProcessState.NotRunning:
                self.unload_model()
                if not self._wait_for_process_exit():
                    return self.control_bridge.set_result(req_id, {
                        "ok": False, "error": "the previous engine did not stop; not starting a second one"})
            if port and not self._free_port(port):
                return self.control_bridge.set_result(req_id, {
                    "ok": False, "error": getattr(self, '_free_port_error', '') or f"port {port} is still busy"})
            dd.setCurrentIndex(index)   # fires model_selected, which loads the params into the editor
            self.load_model(port_override=port or None, control=True)
            running = self.process is not None and self.process.state() != QProcess.ProcessState.NotRunning
            payload = {
                "ok": running, "status": "loading" if running else "unloaded",
                "entry": entry, "port": port or self._loaded_port}
            if not running and self._control_abort_reason:
                payload["error"] = self._control_abort_reason
            self.control_bridge.set_result(req_id, payload)
        except Exception as exc:
            self.control_bridge.set_result(req_id, {"ok": False, "error": str(exc)})

    def start_tuning_wizard(self):
        self.left_panel.show_output_view();
        self.left_panel.clear_output()
        self.left_panel.set_tuning_mode(True)  # TRANSFORM THE BUTTON
        self.left_panel.append_output("=" * 30 + " Starting System Analysis " + "=" * 30)
        self.analysis_results = None
        current_params = {p.key: p.value for p in self.right_panel.get_parameters()}
        # Block tuning wizard for NInfer models
        if is_ninfer_params(self.right_panel.get_parameters()):
            QMessageBox.information(self, "NInfer Model",
                                    "The Tuning Wizard is not available for NInfer models.\n\n"
                                    "NInfer uses a fixed optimized pipeline — configure parameters directly in the editor.")
            self._cancel_tuning_wizard()
            return
        # Block tuning wizard for Strata models: their tuning lives in the JSON config
        if is_strata_params(self.right_panel.get_parameters()):
            QMessageBox.information(self, "Strata Model",
                                    "The Tuning Wizard is not available for Strata models.\n\n"
                                    "Strata's tuning (args, sampling, vision, GPU...) lives inside its JSON config file — "
                                    "edit that file (or point the profile at a different --config).")
            self._cancel_tuning_wizard()
            return
        model_path = current_params.get('-m', current_params.get('--model'))
        if "Executable" not in current_params or not model_path:
            QMessageBox.critical(self, "Prerequisite Missing",
                                 "Tuning requires the 'Executable' and a model path ('-m') to be set in the editor.");
            self._cancel_tuning_wizard()
            return
        if "--jinja" not in current_params:
            self.left_panel.append_output("[INFO] --jinja flag not found. It will be added for the tuning process.")
            self.right_panel.add_parameter_row("--jinja", None)

        # Step 1: Snapshot editor state so wizard-driven populate() calls don't wipe it
        self._wizard_env_vars = self.right_panel.get_env_vars()
        self._wizard_llamacpp_dir = self.right_panel.get_llamacpp_dir()

        QApplication.processEvents()
        analyzer = SystemAnalyzer()
        analysis_generator = analyzer.run_analysis(model_path)
        final_results = {}
        try:
            while True:
                self.left_panel.append_output(next(analysis_generator))
                QApplication.processEvents()
        except StopIteration as e:
            final_results = e.value
        if not final_results:
            self.left_panel.append_output("\n[CRITICAL] System analysis failed. Cannot proceed with tuning.")
            self._cancel_tuning_wizard()
            return
        self.analysis_results = final_results
        summary = "\n" + "-" * 25 + " System & Model Summary " + "-" * 25
        summary += f"\nCPU Cores: {final_results.get('cpu_physical_cores', 'N/A')}"
        ram_info = final_results.get('ram', {})
        summary += f"\nTotal RAM:   {ram_info.get('used_gb', 'N/A')}/{ram_info.get('total_gb', 'N/A')} GB ({ram_info.get('free_gb', 'N/A')} GB Free)" if ram_info else "\nTotal RAM:   N/A"
        if final_results.get("gpus"):
            for gpu in final_results["gpus"]:
                vram_info = gpu.get('vram', {})
                summary += f"\nGPU {gpu['id']}: {gpu['name']} ({vram_info.get('used_gb', 'N/A')}/{vram_info.get('total_gb', 'N/A')} GB VRAM ({vram_info.get('free_gb', 'N/A')} GB Free))" if vram_info else f"\nGPU {gpu['id']}: {gpu['name']} (VRAM info not available)"
        else:
            summary += "\nGPUs: No compatible GPUs detected"
        summary += f"\nModel Size: {final_results.get('model_size_gb', 'N/A')} GB"
        summary += f"\nModel Arch: {final_results.get('model_architecture', 'N/A')}"
        summary += "\n" + "-" * 72
        self.left_panel.append_output(summary)
        QApplication.processEvents()

        

        

        final_params_list = self.right_panel.get_parameters()
        final_params_dict = {p.key: p.value for p in final_params_list}
        # Use the model's actual configured --host/--port (not a hardcoded default) so
        # the wizard's benchmark requests hit the right server.
        wizard_host, wizard_port = self.get_server_address_from_command()
        self.wizard = TuningWizard(self.analysis_results, final_params_dict,
                                   host=wizard_host, port=wizard_port)
        self.wizard_generator = self.wizard.run_tuning_wizard()
        self._advance_wizard()

    def _setup_benchmark_timer(self):
        if self.benchmark_timeout_timer is None:
            self.benchmark_timeout_timer = QTimer(self)
            self.benchmark_timeout_timer.setSingleShot(True)
            self.benchmark_timeout_timer.timeout.connect(self._check_benchmark_timeout)

    def _continue_wizard_benchmark(self):
        self.wizard_timer.stop()
        self.left_panel.append_output("[WIZARD] Triggering 3 API requests for benchmarking...")
        self.log_diagnostic("[DIAGNOSTICS] Starting ApiRequestWorker thread.")
        self.wizard_tps_results.clear()
        self.thread = QThread()
        self.worker = ApiRequestWorker(self.wizard)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.finished.connect(self.thread.quit)
        self.worker.finished.connect(self.worker.deleteLater)
        self.thread.finished.connect(self.thread.deleteLater)
        self.thread.start()
        self._setup_benchmark_timer();
        timeout = getattr(self, 'wizard_current_timeout', 300000)
        self.left_panel.append_output(f"[WIZARD] Setting benchmark timeout to {timeout / 1000:.0f} seconds.")
        self.benchmark_timeout_timer.start(timeout)

    def _check_benchmark_timeout(self):
        if self.wizard_is_benchmarking:
            self.benchmark_timeout_timer.stop()
            if self.wizard_current_is_viability_check == "layer_extraction":
                log_msg = "[WIZARD ERROR] Timed out waiting for model metadata."
                self.unload_model()
            elif self.wizard_current_is_viability_check == "ngl_testing":
                log_msg = "[WIZARD INFO] NGL test timed out, assuming load failure."
                self.unload_model()
            elif len(self.wizard_tps_results) < 3:
                log_msg = "[WIZARD ERROR] Benchmark timed out."
                self._handle_benchmark_result({'success': False, 'error': 'Benchmark timed out'})
            self.left_panel.append_output(log_msg)

    def _handle_benchmark_result(self, result):
        if self.benchmark_timeout_timer and self.benchmark_timeout_timer.isActive(): self.benchmark_timeout_timer.stop()
        log_msg = f"[WIZARD] Benchmark step finished. Average TPS: {result.get('avg_tps', 0.0):.2f}"
        self.left_panel.append_output(log_msg)
        self.unload_model()
        unload_timer = QTimer(self)

        def on_unload_complete():
            self.wizard_is_benchmarking = False
            self._advance_wizard(result)
            unload_timer.stop()

        unload_timer.timeout.connect(lambda: None if self.process is not None else on_unload_complete())
        unload_timer.start(250)

    def _finish_tuning_wizard(self):
        self.log_diagnostic("[DIAGNOSTICS] Wizard generator finished. Cleaning up.")
        self.wizard_timer.stop()
        self.wizard_generator = None
        self.wizard_is_benchmarking = False
        self.left_panel.set_tuning_mode(False)
        self.update_button_states()
        if self.best_params_snapshot:
            if QMessageBox.question(self, "Tuning Complete", "Keep the optimal parameters found by the wizard?",
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                    QMessageBox.StandardButton.Yes) == QMessageBox.StandardButton.Yes:
                self._restore_params_from_snapshot()
                self.right_panel._mark_as_dirty()

        # Step 4: Clean up snapshot so stale values don't leak into future runs
        if hasattr(self, '_wizard_env_vars'): del self._wizard_env_vars
        if hasattr(self, '_wizard_llamacpp_dir'): del self._wizard_llamacpp_dir

    def _update_editor_params(self, params_to_update):
        # Edit the list in place (not through a dict) so repeated flags and extra
        # positional values (empty key) keep their order and are not collapsed.
        updated_params_list = list(self.right_panel.get_parameters())
        for param, value in params_to_update.items():
            if value == 'REMOVE':
                updated_params_list = [p for p in updated_params_list if p.key != param]
                continue
            idx = next((i for i, p in enumerate(updated_params_list) if p.key == param), None)
            if idx is None:
                updated_params_list.append(Parameter(param, value))
            else:
                updated_params_list[idx] = Parameter(param, value)
        self.right_panel.populate(
            updated_params_list,
            self.right_panel.get_model_name(),
            getattr(self, '_wizard_env_vars', self.right_panel.get_env_vars()),
            getattr(self, '_wizard_llamacpp_dir', self.right_panel.get_llamacpp_dir()),
        )
        QApplication.processEvents()

    def _restore_params_from_snapshot(self):
        if not self.best_params_snapshot: return
        command_parts = self.command_builder.parse(self.best_params_snapshot)
        self.right_panel.populate(
            command_parts,
            self.right_panel.get_model_name(),
            getattr(self, '_wizard_env_vars', self.right_panel.get_env_vars()),
            getattr(self, '_wizard_llamacpp_dir', self.right_panel.get_llamacpp_dir()),
        )