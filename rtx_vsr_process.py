#!/usr/bin/env python
"""
RTX Video Super Resolution — Standalone Frame Processor
=========================================================
Runs in a dedicated venv with torch + nvvfx + opencv.
Called by the Nuke node via subprocess in a clean console.

Supports single frame and sequence processing with model
persistence across frames for maximum throughput.

Author:     Leonardo Paolini
Powered by: Claude (Anthropic) + NVIDIA MAXINE VFX SDK
License:    MIT

Usage:
    python rtx_vsr_process.py -i in.exr -o out.exr -s 2 -q HIGH
    python rtx_vsr_process.py -i in.%04d.exr -o out.%04d.exr \\
           -s 2 -q HIGHBITRATE_HIGH --start 1001 --end 1100
"""

# ===================================================================
# DLL BOOTSTRAP — must run before ANY library imports
# ===================================================================

import os
import sys
import ctypes

# Block OpenCV DLL injection at startup
os.environ["OPENCV_SKIP_DLLPATHS"] = "1"

# Enable the EXR codec (disabled by default in OpenCV builds; without this
# every cv2.imread of an .exr returns None)
os.environ["OPENCV_IO_ENABLE_OPENEXR"] = "1"

# Strip cv2 paths from PATH (injected by opencv .pth files)
_path = os.environ.get("PATH", "")
os.environ["PATH"] = os.pathsep.join(
    p for p in _path.split(os.pathsep) if "cv2" not in p.lower()
)

# Register torch DLL directory and pre-load core DLLs
_script_dir = os.path.dirname(os.path.abspath(__file__))
_torch_lib = os.path.join(
    _script_dir, "_venv", "Lib", "site-packages", "torch", "lib")

if sys.platform == "win32" and os.path.isdir(_torch_lib):
    if hasattr(os, "add_dll_directory"):
        os.add_dll_directory(_torch_lib)
    os.environ["PATH"] = _torch_lib + os.pathsep + os.environ["PATH"]

    for dll_name in ["c10.dll", "torch_cpu.dll", "torch_cuda.dll"]:
        dll_path = os.path.join(_torch_lib, dll_name)
        if os.path.isfile(dll_path):
            try:
                ctypes.CDLL(dll_path)
            except Exception:
                pass

# ===================================================================
# IMPORTS — safe to load now
# ===================================================================

import torch

os.environ["OPENCV_IO_ENABLE_OPENEXR"] = "1"
import cv2

import argparse
import time
import numpy as np


# ===================================================================
# QUALITY LEVELS
# ===================================================================

_QUALITY_MAP = None

def _get_quality_map():
    global _QUALITY_MAP
    if _QUALITY_MAP is None:
        from nvvfx import VideoSuperRes
        Q = VideoSuperRes.QualityLevel
        _QUALITY_MAP = {
            "LOW": Q.LOW, "MEDIUM": Q.MEDIUM,
            "HIGH": Q.HIGH, "ULTRA": Q.ULTRA,
            "DENOISE_LOW": Q.DENOISE_LOW, "DENOISE_MEDIUM": Q.DENOISE_MEDIUM,
            "DENOISE_HIGH": Q.DENOISE_HIGH, "DENOISE_ULTRA": Q.DENOISE_ULTRA,
            "DEBLUR_LOW": Q.DEBLUR_LOW, "DEBLUR_MEDIUM": Q.DEBLUR_MEDIUM,
            "DEBLUR_HIGH": Q.DEBLUR_HIGH, "DEBLUR_ULTRA": Q.DEBLUR_ULTRA,
            "HIGHBITRATE_LOW": Q.HIGHBITRATE_LOW,
            "HIGHBITRATE_MEDIUM": Q.HIGHBITRATE_MEDIUM,
            "HIGHBITRATE_HIGH": Q.HIGHBITRATE_HIGH,
            "HIGHBITRATE_ULTRA": Q.HIGHBITRATE_ULTRA,
        }
    return _QUALITY_MAP


def _is_same_res_mode(quality_str):
    """DENOISE and DEBLUR operate at input resolution — scale is ignored."""
    return quality_str.upper().startswith(("DENOISE", "DEBLUR"))


# ===================================================================
# IMAGE I/O
# ===================================================================

def load_image(path: str) -> np.ndarray:
    """Load any image format -> float32 RGB HWC [0,1]."""
    img = cv2.imread(path, cv2.IMREAD_UNCHANGED)
    if img is None:
        raise IOError(f"Cannot load: {path}")
    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2RGB)
    elif img.shape[2] == 4:
        img = cv2.cvtColor(img, cv2.COLOR_BGRA2RGB)
    else:
        img = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
    if img.dtype == np.uint16:
        return img.astype(np.float32) / 65535.0
    elif img.dtype == np.uint8:
        return img.astype(np.float32) / 255.0
    return img.astype(np.float32)


def save_exr(path: str, img: np.ndarray):
    """Save float32 RGB HWC [0,1] -> EXR with ZIP compression."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    bgr = cv2.cvtColor(img, cv2.COLOR_RGB2BGR).astype(np.float32)
    cv2.imwrite(path, bgr, [cv2.IMWRITE_EXR_COMPRESSION, 2])


# ===================================================================
# PROCESSING
# ===================================================================

def process_single(input_path, output_path, scale, quality_str):
    """Process a single frame."""
    from nvvfx import VideoSuperRes

    q = _get_quality_map().get(quality_str.upper())
    if q is None:
        raise ValueError(f"Unknown quality: {quality_str}")

    img = load_image(input_path)
    h, w = img.shape[:2]

    if _is_same_res_mode(quality_str):
        out_w, out_h = w, h
    else:
        out_w, out_h = w * scale, h * scale

    t = torch.from_numpy(img).permute(2, 0, 1).contiguous().clamp(0, 1).cuda()

    t0 = time.perf_counter()
    with VideoSuperRes() as sr:
        sr.output_width = out_w
        sr.output_height = out_h
        sr.quality = q
        sr.load()
        result = torch.from_dlpack(sr.run(t).image).clone()
    elapsed = time.perf_counter() - t0

    save_exr(output_path, result.cpu().numpy().transpose(1, 2, 0))
    print(f"  OK  {w}x{h} -> {out_w}x{out_h}  [{quality_str}]  "
          f"{elapsed:.3f}s  ->  {output_path}")
    sys.stdout.flush()


def process_sequence(input_pat, output_pat, start, end, scale, quality_str):
    """Process a frame range. Keeps model loaded across frames."""
    from nvvfx import VideoSuperRes

    q = _get_quality_map().get(quality_str.upper())
    if q is None:
        raise ValueError(f"Unknown quality: {quality_str}")

    same_res = _is_same_res_mode(quality_str)
    sr = None
    loaded_res = None
    total = end - start + 1

    try:
        for i, frame in enumerate(range(start, end + 1)):
            in_path = input_pat % frame
            out_path = output_pat % frame

            if not os.path.isfile(in_path):
                print(f"  SKIP  frame {frame} (not found)")
                sys.stdout.flush()
                continue

            img = load_image(in_path)
            h, w = img.shape[:2]
            out_w, out_h = (w, h) if same_res else (w * scale, h * scale)

            t = (torch.from_numpy(img)
                 .permute(2, 0, 1).contiguous().clamp(0, 1).cuda())

            if sr is None or loaded_res != (w, h):
                if sr is not None:
                    sr.close()
                sr = VideoSuperRes()
                sr.output_width = out_w
                sr.output_height = out_h
                sr.quality = q
                sr.load()
                loaded_res = (w, h)
                print(f"\n  MODEL  {w}x{h} -> {out_w}x{out_h}  [{quality_str}]")
                sys.stdout.flush()

            t0 = time.perf_counter()
            result = torch.from_dlpack(sr.run(t).image).clone()
            elapsed = time.perf_counter() - t0

            save_exr(out_path, result.cpu().numpy().transpose(1, 2, 0))
            print(f"  [{i+1:>{len(str(total))}}/{total}]  "
                  f"frame {frame}  {elapsed:.3f}s")
            sys.stdout.flush()
    finally:
        if sr is not None:
            sr.close()

    print(f"\n  DONE  {total} frames processed.")
    sys.stdout.flush()


# ===================================================================
# CLI ENTRY POINT
# ===================================================================

def main():
    p = argparse.ArgumentParser(description="RTX VSR Frame Processor")
    p.add_argument("-i", "--input", required=True)
    p.add_argument("-o", "--output", required=True)
    p.add_argument("-s", "--scale", type=int, default=2, choices=[1, 2, 3, 4])
    p.add_argument("-q", "--quality", default="HIGH")
    p.add_argument("--start", type=int, default=None)
    p.add_argument("--end", type=int, default=None)
    args = p.parse_args()

    if args.start is not None and args.end is not None:
        process_sequence(args.input, args.output, args.start, args.end,
                         args.scale, args.quality)
    else:
        process_single(args.input, args.output, args.scale, args.quality)


if __name__ == "__main__":
    import traceback
    _log = os.path.join(_script_dir, "_rtx_error.log")

    try:
        main()
    except Exception:
        with open(_log, "w") as f:
            f.write("=== RTX VSR ERROR LOG ===\n")
            f.write(f"Python: {sys.executable}\n")
            f.write(f"PATH: {os.environ.get('PATH', 'N/A')}\n\n")
            traceback.print_exc(file=f)
        traceback.print_exc()
        sys.exit(1)

    sys.exit(0)
