# RTX Video Super Resolution for Nuke

![NVIDIA RTX](RTX_icon.png)

**AI-powered video/image upscaler for Foundry Nuke using NVIDIA RTX Tensor Cores.**

30× faster than typical AI upscalers. Fraction of the VRAM cost. Powered by the NVIDIA MAXINE Video Effects SDK.

## Features

- **2×, 3×, 4× upscaling** with multiple quality presets
- **Same-resolution Denoise and Deblur** modes
- **Non-blocking execution** — Nuke stays responsive while processing
- **Smart temp frame caching** — skips re-render if input unchanged
- **Source change detection** — warns if upstream input changed since last cache
- **Per-quality output subfolders** — different settings never overwrite each other
- **EXR float32 ZIP output** — VFX-ready
- Works on any **NVIDIA RTX GPU** (30xx / 40xx / 50xx)

## Requirements

- **Windows 10/11** (NVIDIA MAXINE SDK is Windows-only)
- **NVIDIA RTX GPU** with Tensor Cores
- **NVIDIA drivers 560+** (Studio or Game Ready)
- **Python 3.10+** installed and in PATH
- **Nuke 13+**

## Installation

### 1. Copy to .nuke

```
C:\Users\<you>\.nuke\RTX_Upscaler\
    __init__.py
    RTX_Upscaler.py
    rtx_vsr_process.py
    setup_env.bat
    RTX_icon.png
```

### 2. Create the Python environment

Double-click **`setup_env.bat`**. This creates `_venv/` with PyTorch 2.8.0, nvidia-vfx, and OpenCV. Takes ~5 minutes (PyTorch is ~2.5GB).

> **Note:** PyTorch is pinned to 2.8.0 because versions 2.9+ have a [known DLL conflict](https://github.com/pytorch/pytorch/issues/166628) with Qt-based applications like Nuke.

### 3. Configure Nuke

Add to `init.py`:
```python
nuke.pluginAddPath("./RTX_Upscaler")
```

Add to `menu.py`:
```python
import RTX_Upscaler
```

### 4. Launch Nuke

**RTX Tools** appears in the left toolbar and top menu bar.

## Usage

1. Click **RTX Tools → RTX Upscaler** to create the node
2. Connect any image source to the node's input
3. Set **Scale Factor** (2×, 3×, 4×)
4. Set **Quality** (see table below)
5. Set **Output Directory**
6. Choose **Frame Range**
7. Click **EXECUTE**
8. A CMD window opens showing progress — Nuke remains usable
9. When complete, optionally create a Read node with the result

## Quality Modes

| Mode | Best for |
|------|----------|
| **HIGHBITRATE_HIGH** | VFX / comp work (EXR, ProRes) — **recommended** |
| **HIGHBITRATE_ULTRA** | Maximum detail on clean sources |
| **HIGH / ULTRA** | Compressed video (H264, H265) with artifact removal |
| **DENOISE_*** | Same-resolution noise reduction (scale ignored) |
| **DEBLUR_*** | Same-resolution sharpening (scale ignored) |

> For VFX work, always use **HIGHBITRATE** modes. Standard modes apply compression artifact suppression that over-smooths clean footage.

## How It Works

```
Nuke renders input → temp EXR cache → subprocess (clean console)
    → rtx_vsr_process.py (in _venv with torch + nvvfx)
    → NVIDIA RTX Tensor Cores upscale
    → output EXR sequence → Read node in Nuke
```

The subprocess runs in a completely isolated environment (separate CMD window with reset PATH) to avoid DLL conflicts between Nuke's Qt/Python and PyTorch.

## Temp Cache

The node caches rendered input frames in `{output_dir}/_rtx_temp/`. This means:

- **Same input + different quality** → instant re-use, no re-render
- **Input source changed** → automatic detection and warning
- **Clear manually** → use the "Clear Temp Cache" button

## Standalone CLI

The processor script works independently without Nuke:

```powershell
.\_venv\Scripts\Activate.ps1

# Single frame
python rtx_vsr_process.py -i shot.0001.exr -o up.0001.exr -s 2 -q HIGHBITRATE_HIGH

# Sequence
python rtx_vsr_process.py -i shot.%04d.exr -o up.%04d.exr -s 4 -q ULTRA --start 1001 --end 1100
```

## Troubleshooting

| Problem | Solution |
|---------|----------|
| "Python venv not found" | Run `setup_env.bat` first |
| nvidia-vfx won't install | Install [MAXINE VFX SDK](https://developer.nvidia.com/maxine-getting-started#vfx-sdk) manually, then retry |
| CUDA out of memory | Reduce scale factor or process fewer frames |
| Slow first frame | Normal — model loading takes 3-5 seconds |
| Output EXR looks wrong | Check colorspace — output is linear [0,1] |
| c10.dll error | Ensure torch 2.8.0 (not 2.9+) — run setup_env.bat |

## Credits

- **Author:** Leonardo Paolini
- **AI Development:** Claude (Anthropic)
- **Upscaling Engine:** NVIDIA MAXINE Video Effects SDK
- **License:** MIT
