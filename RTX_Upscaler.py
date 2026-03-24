"""
RTX Video Super Resolution — Nuke Node v1.0
=============================================
AI-powered video/image upscaler for Foundry Nuke using NVIDIA RTX Tensor Cores.
Powered by the NVIDIA MAXINE Video Effects SDK (nvvfx).

30x faster than typical AI upscalers. Fraction of the VRAM.

Features:
    - 2x / 3x / 4x upscaling with multiple quality presets
    - Same-resolution Denoise and Deblur modes
    - Non-blocking execution (Nuke stays responsive)
    - Smart temp frame caching (skips re-render if unchanged)
    - Per-quality output subfolders (no overwrites)
    - Works on any RTX GPU (30xx / 40xx / 50xx)

Installation:
    Copy RTX_Upscaler/ folder to ~/.nuke/
    Add to init.py:  nuke.pluginAddPath("./RTX_Upscaler")
    Add to menu.py:  import RTX_Upscaler
    Run setup_env.bat to create the Python venv with dependencies.

Author:     Leonardo Paolini
Powered by: Claude (Anthropic) + NVIDIA MAXINE VFX SDK
License:    MIT
Repository: https://github.com/leonardovfx/RTX_Upscaler_Nuke
"""

import nuke
import os
import sys
import subprocess
import re
import threading
import glob

__version__ = "1.0.0"
__author__ = "Leonardo Paolini"

# ---------------------------------------------------------------------------
# Paths — all relative to this file for portability
# ---------------------------------------------------------------------------

_DIR = os.path.dirname(os.path.abspath(__file__)).replace("\\", "/")
_PROCESSOR = os.path.join(_DIR, "rtx_vsr_process.py").replace("\\", "/")
_ICON = os.path.join(_DIR, "RTX_icon.png").replace("\\", "/")
_VENV_PYTHON = os.path.join(_DIR, "_venv", "Scripts", "python.exe").replace("\\", "/")

# Global process tracker — prevents double execution
_running_process = None


# ===================================================================
# NODE CREATION
# ===================================================================

def create_rtx_upscaler():
    """Create the RTX_Upscaler node in the DAG."""

    node = nuke.createNode("NoOp", inpanel=False)
    node.setName("RTX_Upscaler")
    node["hide_input"].setValue(False)

    # Tab
    tab = nuke.Tab_Knob("rtx_tab", "RTX Video Super Resolution")
    node.addKnob(tab)

    # Header
    header = nuke.Text_Knob("rtx_header", "",
        "<b><font size=4 color=#76B900>"
        "NVIDIA RTX Video Super Resolution</font></b>")
    node.addKnob(header)
    node.addKnob(nuke.Text_Knob("div1", ""))

    # Scale Factor
    scale_knob = nuke.Enumeration_Knob("rtx_scale", "Scale Factor",
                                        ["2x", "3x", "4x"])
    scale_knob.setTooltip(
        "Upscale multiplier applied to width and height.\n"
        "Ignored for Denoise/Deblur modes (same-resolution).")
    node.addKnob(scale_knob)

    # Quality
    quality_knob = nuke.Enumeration_Knob("rtx_quality", "Quality", [
        "LOW", "MEDIUM", "HIGH", "ULTRA",
        "HIGHBITRATE_LOW", "HIGHBITRATE_MEDIUM",
        "HIGHBITRATE_HIGH", "HIGHBITRATE_ULTRA",
        "DENOISE_LOW", "DENOISE_MEDIUM", "DENOISE_HIGH", "DENOISE_ULTRA",
        "DEBLUR_LOW", "DEBLUR_MEDIUM", "DEBLUR_HIGH", "DEBLUR_ULTRA",
    ])
    quality_knob.setValue("HIGHBITRATE_HIGH")
    quality_knob.setTooltip(
        "Standard: general upscaling with compression artifact removal\n"
        "Highbitrate: for clean sources — EXR, ProRes (recommended for VFX)\n"
        "Denoise: same-resolution noise reduction (scale ignored)\n"
        "Deblur: same-resolution sharpening (scale ignored)")
    node.addKnob(quality_knob)
    node.addKnob(nuke.Text_Knob("div2", ""))

    # Frame Range
    range_knob = nuke.Enumeration_Knob("rtx_range", "Frame Range",
        ["Input Range", "Global (Project)", "Current Frame", "Custom"])
    node.addKnob(range_knob)

    custom_knob = nuke.String_Knob("rtx_custom_range", "")
    custom_knob.clearFlag(nuke.STARTLINE)
    custom_knob.setValue("1001-1100")
    node.addKnob(custom_knob)

    range_display = nuke.String_Knob("rtx_range_display", "")
    range_display.clearFlag(nuke.STARTLINE)
    range_display.setFlag(nuke.READ_ONLY)
    range_display.setVisible(False)
    node.addKnob(range_display)

    node.addKnob(nuke.Text_Knob("div3", ""))

    # Output Directory
    output_knob = nuke.File_Knob("rtx_output", "Output Directory")
    output_knob.setTooltip(
        "Root output directory.\n"
        "A subfolder is created per quality mode to avoid overwrites.")
    node.addKnob(output_knob)
    node.addKnob(nuke.Text_Knob("div4", ""))

    # Execute button
    exec_knob = nuke.PyScript_Knob("rtx_execute", "<b>EXECUTE</b>",
        "RTX_Upscaler.execute_upscale(nuke.thisNode())")
    exec_knob.setFlag(nuke.STARTLINE)
    node.addKnob(exec_knob)

    # Status
    status_knob = nuke.Text_Knob("rtx_status", "",
                                  "<font color=grey>Ready</font>")
    status_knob.clearFlag(nuke.STARTLINE)
    node.addKnob(status_knob)

    node.addKnob(nuke.Text_Knob("div5", ""))

    # Cache management
    clear_knob = nuke.PyScript_Knob("rtx_clear_cache", "Clear Temp Cache",
        "RTX_Upscaler.clear_temp_cache(nuke.thisNode())")
    node.addKnob(clear_knob)

    cache_info = nuke.Text_Knob("rtx_cache_info", "", "")
    cache_info.clearFlag(nuke.STARTLINE)
    node.addKnob(cache_info)

    # Advanced (collapsed)
    node.addKnob(nuke.Tab_Knob("rtx_adv_tab", "Advanced",
                                 nuke.TABBEGINCLOSEDGROUP))
    python_knob = nuke.File_Knob("rtx_python", "Python Executable")
    python_knob.setValue(_VENV_PYTHON)
    node.addKnob(python_knob)
    node.addKnob(nuke.Tab_Knob("rtx_adv_end", "Advanced",
                                 nuke.TABENDGROUP))

    # Appearance
    node["note_font_size"].setValue(14)
    node["tile_color"].setValue(0x76B900FF)

    _update_range_display(node)
    return node


# ===================================================================
# UI CALLBACKS
# ===================================================================

def _on_knob_changed():
    """Global knobChanged handler — updates frame range display."""
    node = nuke.thisNode()
    knob = nuke.thisKnob()
    if node.knob("rtx_tab") is None:
        return
    if knob.name() == "rtx_range":
        _update_range_display(node)


def _update_range_display(node):
    """Toggle custom range field visibility and show computed range."""
    mode = node["rtx_range"].value()
    is_custom = (mode == "Custom")
    node["rtx_custom_range"].setVisible(is_custom)
    node["rtx_range_display"].setVisible(not is_custom)
    if not is_custom:
        try:
            start, end = _get_frame_range(node)
            node["rtx_range_display"].setValue(f"{start}-{end}")
        except Exception:
            node["rtx_range_display"].setValue("(connect input)")


nuke.addKnobChanged(_on_knob_changed, nodeClass="NoOp")


# ===================================================================
# HELPERS
# ===================================================================

def _get_frame_range(node):
    """Parse frame range from node knobs. Returns (start, end)."""
    mode = node["rtx_range"].value()
    if mode == "Current Frame":
        f = nuke.frame()
        return (f, f)
    elif mode == "Global (Project)":
        return (int(nuke.root()["first_frame"].value()),
                int(nuke.root()["last_frame"].value()))
    elif mode == "Input Range":
        inp = node.input(0)
        if inp is None:
            raise RuntimeError("No input connected.")
        return (inp.firstFrame(), inp.lastFrame())
    elif mode == "Custom":
        raw = node["rtx_custom_range"].value().strip()
        m = re.match(r"(\d+)\s*[-\u2013]\s*(\d+)", raw)
        if not m:
            raise RuntimeError(f"Invalid custom range: '{raw}'")
        return (int(m.group(1)), int(m.group(2)))
    raise RuntimeError(f"Unknown range mode: {mode}")


def _get_scale(node):
    """Parse scale factor from knob value."""
    return int(node["rtx_scale"].value()[0])


def _get_input_info(node):
    """Walk upstream to find a Read node. Returns (source, file_path, basename)."""
    inp = node.input(0)
    if inp is None:
        raise RuntimeError("No input connected.")

    source = inp
    while source is not None:
        if source.Class() == "Read" and source.knob("file"):
            break
        source = source.input(0) if source.inputs() > 0 else None

    if source is None or not source.knob("file"):
        raise RuntimeError("Cannot find a Read node upstream.")

    file_path = source["file"].value()
    basename = os.path.splitext(os.path.basename(file_path))[0]
    basename = re.sub(r'[._%]?\d+$', '', basename)
    basename = re.sub(r'%\d*d', '', basename)
    basename = basename.rstrip("._- ") or source.name()

    return source, file_path, basename


# ===================================================================
# TEMP CACHE MANAGEMENT
# ===================================================================

def _check_temp_cache(temp_dir, frame_start, frame_end, source_file):
    """Check if cached temp frames exist and input source hasn't changed."""
    fp_path = os.path.join(temp_dir, "_rtx_source.txt")

    # Fingerprint check — detect input change
    if os.path.isfile(fp_path):
        with open(fp_path, "r") as f:
            cached_source = f.read().strip()
        if cached_source != source_file:
            if nuke.ask(
                "Input source has changed since temp frames were cached.\n\n"
                f"Cached: {cached_source}\n"
                f"Current: {source_file}\n\n"
                "Re-render temp frames?"):
                return False

    # Check all frames in range exist
    for frame in range(frame_start, frame_end + 1):
        path = os.path.join(temp_dir, f"_rtx_input.{frame:04d}.exr")
        if not os.path.isfile(path):
            return False
    return True


def _save_cache_fingerprint(temp_dir, source_file):
    """Save source path so we can detect input changes on next run."""
    fp_path = os.path.join(temp_dir, "_rtx_source.txt")
    with open(fp_path, "w") as f:
        f.write(source_file)


def _render_input_to_temp(node, temp_dir, frame_start, frame_end):
    """Render node input to temp EXR files. Returns file pattern."""
    inp = node.input(0)
    if inp is None:
        raise RuntimeError("No input connected.")

    pattern = os.path.join(temp_dir, "_rtx_input.%04d.exr").replace("\\", "/")
    write = nuke.nodes.Write()
    write.setInput(0, inp)
    write["file"].setValue(pattern)
    write["file_type"].setValue("exr")
    write["datatype"].setValue("32 bit float")
    write["compression"].setValue("Zip (1 scanline)")
    write["channels"].setValue("rgb")

    try:
        nuke.execute(write, frame_start, frame_end)
    finally:
        nuke.delete(write)

    return pattern


def clear_temp_cache(node):
    """Clear temp cache — triggered by the Clear Temp Cache button."""
    output_dir = node["rtx_output"].value().strip()
    if not output_dir:
        nuke.message("No output directory set.")
        return

    temp_dir = os.path.join(output_dir, "_rtx_temp")
    if not os.path.isdir(temp_dir):
        node["rtx_cache_info"].setValue("<font color=grey>No cache.</font>")
        return

    files = glob.glob(os.path.join(temp_dir, "_rtx_input.*.exr"))
    fp = os.path.join(temp_dir, "_rtx_source.txt")

    if not files:
        node["rtx_cache_info"].setValue("<font color=grey>Cache empty.</font>")
        return

    if nuke.ask(f"Delete {len(files)} cached temp frames?"):
        for f in files:
            try:
                os.remove(f)
            except OSError:
                pass
        if os.path.isfile(fp):
            os.remove(fp)
        try:
            os.rmdir(temp_dir)
        except OSError:
            pass
        node["rtx_cache_info"].setValue(
            f"<font color=grey>Cleared {len(files)} files.</font>")


# ===================================================================
# NON-BLOCKING PROCESS MANAGEMENT
# ===================================================================

def _on_process_complete(node, process, output_dir, output_pattern,
                          frame_start, frame_end, scale, quality):
    """Called in Nuke's main thread when the subprocess finishes."""
    global _running_process
    _running_process = None

    total_frames = frame_end - frame_start + 1
    status = node["rtx_status"]

    # Clean up launcher .bat
    bat_path = os.path.join(output_dir, "_rtx_run.bat")
    try:
        if os.path.isfile(bat_path):
            os.remove(bat_path)
    except OSError:
        pass

    if process.returncode != 0:
        # Detect user kill vs real error
        killed = (process.returncode in (-1, 1, 3221225786)
                  or process.returncode < 0)
        err_log = os.path.join(_DIR, "_rtx_error.log")

        if killed and not os.path.isfile(err_log):
            status.setValue("<font color=orange>Stopped by user.</font>")
            nuke.message("RTX VSR process was stopped.")
        else:
            err_msg = "Process failed. Check the CMD window."
            if os.path.isfile(err_log):
                with open(err_log, "r") as f:
                    err_msg = f.read()[:800]
            status.setValue("<font color=red>FAILED</font>")
            nuke.message(f"RTX VSR failed:\n\n{err_msg}")
        return

    # Success
    status.setValue(
        f"<font color=#76B900>DONE — {total_frames} frames</font>")

    if nuke.ask(f"Upscale complete! {total_frames} frames.\n\n"
                f"Create a Read node with the result?"):
        read = nuke.nodes.Read()
        read["file"].setValue(output_pattern)
        read["first"].setValue(frame_start)
        read["last"].setValue(frame_end)
        read["origfirst"].setValue(frame_start)
        read["origlast"].setValue(frame_end)
        read["label"].setValue(f"RTX {scale}x {quality}")
        read.setXYpos(node.xpos() + 150, node.ypos())


def _wait_for_process(node, process, output_dir, output_pattern,
                       frame_start, frame_end, scale, quality):
    """Background thread: waits for process, then updates UI in main thread."""
    process.wait()
    nuke.executeInMainThread(
        _on_process_complete,
        args=(node, process, output_dir, output_pattern,
              frame_start, frame_end, scale, quality)
    )


# ===================================================================
# MAIN EXECUTE
# ===================================================================

def execute_upscale(node):
    """Main entry point — triggered by the EXECUTE button."""
    global _running_process

    status = node["rtx_status"]

    # Prevent double execution
    if _running_process is not None and _running_process.poll() is None:
        nuke.message(
            "RTX VSR is already running.\n"
            "Wait for it to finish or close the CMD window.")
        return

    python_exe = node["rtx_python"].value()
    if not os.path.isfile(python_exe):
        status.setValue(
            "<font color=red>ERROR: Python venv not found. "
            "Run setup_env.bat first.</font>")
        return

    output_dir = node["rtx_output"].value().strip()
    if not output_dir:
        status.setValue("<font color=red>ERROR: Set an output directory.</font>")
        return

    try:
        frame_start, frame_end = _get_frame_range(node)
        source_node, source_file, basename = _get_input_info(node)
        scale = _get_scale(node)
        quality = node["rtx_quality"].value()
    except Exception as e:
        status.setValue(f"<font color=red>ERROR: {e}</font>")
        return

    total_frames = frame_end - frame_start + 1

    # Confirm
    if not nuke.ask(
        f"RTX Video Super Resolution\n\n"
        f"Input: {basename}\n"
        f"Scale: {scale}x | Quality: {quality}\n"
        f"Frames: {frame_start}-{frame_end} ({total_frames} frames)\n"
        f"Output: {output_dir}\n\nProceed?"):
        return

    # --- Prepare directories ---
    os.makedirs(output_dir, exist_ok=True)
    temp_dir = os.path.join(output_dir, "_rtx_temp").replace("\\", "/")
    os.makedirs(temp_dir, exist_ok=True)

    # Output subfolder: {basename}_RTXx{scale}_{quality}/
    sub_dir = os.path.join(
        output_dir, f"{basename}_RTXx{scale}_{quality}").replace("\\", "/")
    os.makedirs(sub_dir, exist_ok=True)

    # --- Temp cache with source fingerprinting ---
    input_pattern = os.path.join(
        temp_dir, "_rtx_input.%04d.exr").replace("\\", "/")

    if _check_temp_cache(temp_dir, frame_start, frame_end, source_file):
        status.setValue("<font color=cyan>Using cached temp frames.</font>")
        nuke.updateUI()
    else:
        status.setValue("<font color=yellow>Rendering input frames...</font>")
        nuke.updateUI()
        input_pattern = _render_input_to_temp(
            node, temp_dir, frame_start, frame_end)
        _save_cache_fingerprint(temp_dir, source_file)

    # Update cache info display
    cached = glob.glob(os.path.join(temp_dir, "_rtx_input.*.exr"))
    node["rtx_cache_info"].setValue(
        f"<font color=grey>{len(cached)} cached frames</font>")

    # --- Build output pattern ---
    output_pattern = os.path.join(
        sub_dir, f"{basename}_RTXx{scale}.%04d.exr").replace("\\", "/")

    # --- Build command ---
    if frame_start == frame_end:
        proc_args = [
            _PROCESSOR.replace("/", "\\"),
            "-i", (input_pattern % frame_start).replace("/", "\\"),
            "-o", (output_pattern % frame_start).replace("/", "\\"),
            "-s", str(scale), "-q", quality,
        ]
    else:
        proc_args = [
            _PROCESSOR.replace("/", "\\"),
            "-i", input_pattern.replace("/", "\\"),
            "-o", output_pattern.replace("/", "\\"),
            "-s", str(scale), "-q", quality,
            "--start", str(frame_start), "--end", str(frame_end),
        ]

    # --- Write .bat launcher (resets env to avoid Nuke DLL conflicts) ---
    venv_bin = os.path.dirname(python_exe).replace("/", "\\")
    venv_root = os.path.dirname(venv_bin)
    torch_lib = os.path.join(
        venv_root, "Lib", "site-packages", "torch", "lib"
    ).replace("/", "\\")
    py_exe = python_exe.replace("/", "\\")

    args_str = " ".join(f'"{a}"' for a in proc_args)
    args_str = args_str.replace("%", "%%")

    bat_path = os.path.join(output_dir, "_rtx_run.bat").replace("/", "\\")

    bat_content = f"""@echo off
title RTX Video Super Resolution — Processing
REM Auto-generated by RTX_Upscaler v{__version__}
REM Resets environment to avoid Nuke DLL conflicts with torch.

set PYTHONPATH=
set PYTHONHOME=
set PYTHONSTARTUP=
set NUKE_PATH=
set OFX_PLUGIN_PATH=
set OPENCV_SKIP_DLLPATHS=1

set PATH={venv_bin};{torch_lib};%SystemRoot%\\system32;%SystemRoot%;C:\\Program Files\\Python311
if defined CUDA_PATH set PATH=%PATH%;%CUDA_PATH%\\bin

echo.
echo  =============================================
echo   RTX Video Super Resolution v{__version__}
echo   Scale: {scale}x  Quality: {quality}
echo   Frames: {frame_start}-{frame_end} ({total_frames} total)
echo  =============================================
echo.

"{py_exe}" {args_str}

set RTX_EXIT=%ERRORLEVEL%

if %RTX_EXIT% NEQ 0 (
    echo.
    echo  [FAILED] Exit code: %RTX_EXIT%
    echo  Press any key to close...
    pause >nul
) else (
    echo.
    echo  [DONE] All frames processed successfully.
    echo  Closing in 3 seconds...
    timeout /t 3 >nul
)

exit /b %RTX_EXIT%
"""

    with open(bat_path, "w") as f:
        f.write(bat_content)

    # --- Clear stale error log ---
    err_log = os.path.join(_DIR, "_rtx_error.log")
    if os.path.isfile(err_log):
        try:
            os.remove(err_log)
        except OSError:
            pass

    # --- Launch (non-blocking, new console window) ---
    status.setValue(
        f"<font color=yellow>Processing {total_frames} frames... "
        f"(see CMD window)</font>")
    nuke.updateUI()

    process = subprocess.Popen(
        ["cmd.exe", "/c", bat_path],
        creationflags=0x00000010,  # CREATE_NEW_CONSOLE
        shell=False,
    )

    _running_process = process

    # Background thread waits for completion
    watcher = threading.Thread(
        target=_wait_for_process,
        args=(node, process, output_dir, output_pattern,
              frame_start, frame_end, scale, quality),
        daemon=True,
    )
    watcher.start()
    # Control returns to Nuke immediately


# ===================================================================
# MENU REGISTRATION
# ===================================================================

def _register():
    icon = _ICON if os.path.isfile(_ICON) else ""
    toolbar = nuke.toolbar("Nodes")
    rtx_menu = toolbar.addMenu("RTX Tools", icon=icon)
    rtx_menu.addCommand("RTX Upscaler",
                         "RTX_Upscaler.create_rtx_upscaler()", icon=icon)
    menubar = nuke.menu("Nuke")
    rtx_top = menubar.addMenu("RTX Tools")
    rtx_top.addCommand("RTX Upscaler",
                         "RTX_Upscaler.create_rtx_upscaler()")

_register()
