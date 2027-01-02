# Verilator Simulator, SDL2 GUI & Verification

[← Back to README](../Readme.md)

The Verilator C++ simulator (`Vmindset_top`) and automated verification suite support **Linux**, **macOS** (Apple Silicon & Intel via Homebrew), and **Windows** (native **MSYS2 UCRT64** or **WSL2**). `libpng` is auto-detected via `pkg-config` and falls back to a built-in zero-dependency PNG writer when unavailable (`USE_LIBPNG=0`).

## Platform Support Matrix

| Platform | Verilator Lint (`-Wall`) | Headless & SDL2 Simulator (`Vmindset_top`) | End-to-End Frame, Audio, NVRAM, SASI, RS-232 & SDL2 Tests (`pytest`) | Subsystem Unit Tests (`cocotb` VPI) |
| --- | :---: | :---: | :---: | :---: |
| **Linux** (Ubuntu / Debian) | Yes | Yes | Yes (12 tests) | Yes (40 tests) |
| **macOS** (Apple Silicon & Intel) | Yes | Yes | Yes (12 tests) | Yes (40 tests) |
| **Windows** (Native MSYS2 UCRT64) | Yes | Yes (`.exe`) | Yes (12 tests) | Use WSL2\* |
| **Windows** (WSL2) | Yes | Yes | Yes (12 tests) | Yes (40 tests) |

*\*Upstream `cocotb` only compiles its Verilator VPI bridge (`libcocotbvpi_verilator`) on POSIX platforms; native Windows MSYS2 runs full Verilator linting, builds `Vmindset_top.exe`, and executes all 12 end-to-end 80186/VDP/GCP/Sound/NVRAM/Floppy/SASI/RS-232/Cart/Mindset II/SDL2 `pytest` tests.*

## Installation & Building

### Linux (Ubuntu / Debian) & Windows WSL2

```bash
sudo apt-get install -y verilator libpng-dev libsdl2-dev pkg-config python3-venv
python3 -m venv .venv && source .venv/bin/activate
pip install "cocotb<2" pytest pillow   # use `cocotb` (2.x) if Verilator >= 5.036

# Run full verification suite (lint + all 52 tests)
make -C sim test
```

### macOS (Apple Silicon & Intel via Homebrew + `pyenv` Python 3.14)

```bash
./sim/setup_macos.sh    # installs Verilator/SDL2/pyenv, sets local Python 3.14, creates .venv
source .venv/bin/activate
make -C sim test
```

### Windows (Native MSYS2 UCRT64 via PowerShell)

1. Install [MSYS2](https://www.msys2.org/) (e.g. `winget install --id MSYS2.MSYS2 -e`).
2. Run the setup and verification scripts from PowerShell:

```powershell
.\sim\setup_windows.ps1
.\sim\run_sim.ps1 test
```

## Interactive Real-Time SDL2 + Dear ImGui Simulator

When SDL2 is installed (`USE_SDL2=auto`), `Vmindset_top` provides a real-time SDL2 window (`752×480` RGB24 with optional live NTSC composite preview), 48 kHz stereo PCM audio output, live keyboard/mouse/gamepad input, and an integrated **Dear ImGui** overlay (`USE_IMGUI=auto`, rendered via `SDL_Renderer2` with zero extra dependencies):

- **Top Menu Bar** (`Machine`, `Video`, `Audio`, `Drives`, `Windows`, plus live front-panel LEDs & FPS/MHz strip)
- **Drives & Media Manager**: inspect Floppy `A:`/`B:`, Hard Disk `C:`, Cart `1`/`2`, and System NVRAM, or mount/eject/swap floppies at runtime
- **Live Controls**: pause/resume (`Ctrl+Shift+P`), live NTSC hue slider, front-panel LED & CPU status window, and toggleable subsystem trace logs (`IO`, `FDC`, `SASI`, `PCB`, `VDP`, `SND`, `RS-232`)
- Press **`Ctrl+Shift+O`** anytime to hide/show the ImGui overlay, or pass `--no-imgui` at launch for raw video only.

```bash
# Build simulator optimized for interactive speed (TRACE=0 disables VCD overhead)
make -C sim clean && make -C sim sim TRACE=0

# Launch real-time SDL2 + ImGui window with Mindset ROMs and a boot floppy (.img, .dsk, or .imd)
# (On Windows MSYS2, run ./sim/build/Vmindset_top.exe)
./sim/build/Vmindset_top --gui --scale 2 \
  --bios boot.rom \
  --floppy-a dos.img \
  --nvram mindset.nvram
```

## Accessing Mindset System Configuration

By default, battery-backed System NVRAM and the host Real-Time Clock are active (`1. Cart 1 | 2. Cart 2 | 3. Disk`), so the Mindset skips the red `Power Fail` screen and boots automatically. You can open **Mindset System Configuration** anytime in any of the following ways:

| Method | Works When | Notes |
| --- | --- | --- |
| **`F11`** (single key) | Anytime after POST in `--gui` | Automatically sends Mindset `Alt + Sys Config` (unshifted `Sys Config` is unused by Mindset BIOS) |
| **`Alt+F11`** | Anytime after POST in `--gui` | Authentic Mindset hardware `Alt + Sys Config` key combination |
| **`Ctrl+Shift+B`** or **`Ctrl+Shift+F11`** | Anytime after POST in `--gui` | OS-safe simulator hotkeys when macOS, Windows, or Linux intercepts `F11` / `Alt+F11` |
| **ImGui `Machine → System Configuration`** | Anytime after POST in `--gui` | One-click menu trigger (also available on the Status & LEDs window) |
| **`--setup`** (or **`--sys-config`**) | At launch (`--gui` or headless) | Boots straight into System Configuration while keeping your saved `--nvram` settings and live host clock intact (no `Power Fail`) |
| **`--power-fail`** | At launch (`--gui` or headless) | Emulates dead NVRAM batteries, halting at the authentic red `Power Fail` System Configuration screen |

To exit System Configuration and boot, press **`Alt+F12`** or **`Ctrl+Shift+A`**. Pass `--nvram mindset.nvram` to save Setup changes across runs.

## CLI Options Reference

### ROMs, NVRAM & Boot
- `--bios <file>` / `--rom-lo <lo> --rom-hi <hi>`: Load a 32/64 KB flat BIOS, 38 KB (M1001) or 70 KB (Mindset II) concatenated `boot.rom`, or interleaved 16/32 KB even/odd BIOS EPROMs (`Vmindset_top` auto-detects 32 KB vs. 64 KB BIOSes)
- `--sys-rom <file>`, `--snd-rom <file>`, `--kbd-rom <file>`: Load separate 2 KB MCU ROMs when using a flat 32/64 KB BIOS
- `--mindset2` / `--m1001`: Force the Mindset II (`512 KB` RAM / `128 KB` VRAM) or M1001 (`256 KB` RAM / `32 KB` VRAM) hardware profile regardless of BIOS size
- `--ram-kb <256|512>` / `--vram-kb <32|128>`: Individually override System RAM (`256` or `512` KB) or Video RAM (`32` or `128` KB)
- `--nvram <file>`: Load and persist the System `i8042` MCU's 32-byte battery-backed NVRAM (`RAM[0x20–0x3F]`) across sessions
- `--setup` (or `--sys-config`): Automatically open Mindset System Configuration right after POST while preserving NVRAM & live RTC
- `--power-fail`: Disable battery-backed NVRAM to show the authentic Mindset `Power Fail` System Configuration screen on cold boot

### Drives & Expansion Modules
- `--floppy-a <file>` / `--floppy-b <file>` / `--floppy-a-ro` / `--floppy-b-ro`: Mount raw `.IMG`/`.DSK` or ImageDisk `.IMD` floppy images; writes to raw `.IMG`/`.DSK` floppies persist on exit unless write-protected (`--floppy-a-ro` / `--floppy-b-ro`), while `.IMD` archives are never overwritten
- `--hd <file>` / `--hd-ro`: Mount a raw `.HDV`/`.IMG` SASI hard disk image as Drive `C:` (auto-enables Slot 2 SASI; auto-detects 10 MB ST-412 / 20 MB HH-725 / 57 MB; persists writes on exit unless `--hd-ro`)
- `--cf <file>` / `--cf-ro`: Put a raw CompactFlash card image in the Slot 4 CompactFlash module (needs the XTIDE Universal BIOS cartridge as `--cart1` or `--cart2`; writes persist on exit; with `--cf-ro` writes fail)
- `--cart1 <file>` / `--cart1-lo <lo[,lo2]> --cart1-hi <hi[,hi2]>` / `--cart1-nvram` / `--cart1-nvram-file <file>`: Load Left Cart 1 (`0x80000–0x9FFFF`, up to 128 KB flat or comma-separated split even/odd EPROMs) and/or enable writable NVRAM (`0x80000` 64 KB pure or `0x90000` 4 KB hybrid; `--cart1-nvram-file` auto-enables NVRAM and loads/saves it on disk)
- `--cart2 <file>` / `--cart2-lo <lo[,lo2]> --cart2-hi <hi[,hi2]>` / `--cart2-nvram` / `--cart2-nvram-file <file>`: Load Right Cart 2 (`0xC0000–0xDFFFF`, up to 128 KB flat or comma-separated split even/odd EPROMs, e.g. Video Titler v1.06) and/or enable writable NVRAM (`0xC0000` 32 KB pure or `0xD0000` 4 KB hybrid; `--cart2-nvram-file` auto-enables NVRAM and loads/saves it on disk)
- `--mouse-port <a|b>`: Select Mindset controller port for mouse (`b` default: Mouse on Port B, Joystick on A; `a`: Mouse on Port A, Joystick on B for `MOUSE.EXE`)
- `--stereo` / `--rs232` / `--sasi` *(all disabled by default)*: Enable optional Slot 0 Stereo Sound, Slot 1 RS-232 Serial, or Slot 2 SASI Hard Disk modules (`--no-stereo`, `--no-rs232`, `--no-sasi` explicitly force them off; `--rs232-loopback`/`--rs232-tcp` auto-enable RS-232 and `--hd` auto-enables SASI)
- `--rs232-loopback`: Auto-enable Slot 1 RS-232 and wire external loopback (`TXD→RXD`, `RTS→CTS`, `DTR→DSR`)
- `--rs232-tcp <port>` / `--rs232-baud <rate>`: Auto-enable Slot 1 RS-232 and bridge UART to a local TCP server (`127.0.0.1:<port>`, 8N1, default `9600` baud)

### Video, Audio, Capture & Diagnostics
- `--gui` (or `--sdl`) / `--scale <N>` / `--mouse-grab` / `--no-imgui`: Open real-time SDL2 window, set integer scale, capture mouse at startup, or disable the Dear ImGui overlay
- `--composite` (or `--ntsc`) / `--ntsc-hue <deg>`: Enable optional NTSC composite color-artifact & CRT gamma preview filter (default hue `0°`)
- `--no-audio` / `--audio-rate <Hz>` / `--beeper-hz <Hz>` / `--wav <out.wav>`: Disable live audio, select sample rate (default `48000`), set System MCU `P2.5` on-board beeper pitch (default `2400`, `0` silences), or record stereo 16-bit PCM WAV
- `--record <out.avi|mp4>` (alias `--video`): Record `752×480` video at exact NTSC `59.94 fps` (`60000/1001`) + synchronized 16-bit stereo PCM audio (including active `--composite` filter). `.avi` writes natively with zero external dependencies; `.mp4`, `.mkv`, `.mov`, `.webm`, and `.gif` automatically transcode via `ffmpeg` on close (falling back to `.avi` if `ffmpeg` is not installed)
- `--cycles <N>` / `--frames <N>` / `--stop-on-hlt` / `--screenshot <out.png>` / `--trace <out.vcd>`: Headless simulation limits and output capture
- `--log-io`, `--log-fdc`, `--log-pcb`, `--log-vdp`, `--log-gcp`, `--log-snd`, `--log-rs232`, `--log-sasi`, `--log-cf`: Print subsystem I/O and diagnostic traces to stdout

## SDL2 Input & Simulator Hotkeys

- **Keyboard**: Mapped directly to the Mindset 11×9 matrix (`F11` = Sys Config, `F12` = Reset, `Left Super/Win` = Start, `Right Super/Win` = Break)
- **Mouse**: Click inside the Mindset screen to capture mouse; press **Right Ctrl** (or **Ctrl+Shift+G**) to release
- **Gamepad / Joystick**: Hot-pluggable SDL2 GameController / USB Joystick mapped to Mindset Joystick (`D-Pad` / Left Stick + `A`/`X` = Button 1, `B`/`Y` = Button 2)
- **Simulator Hotkeys**:
  - `Ctrl+Shift+O`: Toggle Dear ImGui overlay (menu bar & floating windows)
  - `Ctrl+Shift+P`: Pause / resume simulation
  - `Ctrl+Shift+B` (or `Ctrl+Shift+F11` / `F11` / `Alt+F11`): Open Mindset System Configuration
  - `Ctrl+Shift+A` (or `Alt+F12`): Send Mindset `Alt-Reset` (exit System Configuration / warm reboot)
  - `Ctrl+Shift+C`: Toggle `NTSC` composite / `RGB` output
  - `Ctrl+Shift+F`: Toggle fullscreen
  - `Ctrl+Shift+G` (or `Right Ctrl`): Toggle mouse capture
  - `Ctrl+Shift+M`: Toggle audio mute
  - `Ctrl+Shift+R`: Hard reset Mindset
  - `Ctrl+Shift+S`: Save PNG snapshot (`mindset_snap_NNNN.png`)
  - `Ctrl+Shift+V`: Start / stop video + stereo audio recording (`mindset_rec_NNNN.avi`, also in ImGui **Machine → Start/Stop Video Recording** with live `[REC MM:SS]` indicator)
  - `Ctrl+Shift+X`: Swap Floppy `A:` ↔ `B:` at runtime
  - `Ctrl+Shift+Q`: Quit simulator

## Individual Make Targets & Headless CLI

```bash
# Lint all RTL with Verilator (-Wall)
make -C sim lint

# Build Verilator C++ simulator
make -C sim sim

# Run full verification suite (lint + 61 cocotb unit/system tests + 27 pytest tests)
make -C sim test
```

Headless capture example:
```bash
./sim/build/Vmindset_top \
  --bios boot.rom \
  --floppy-a dos.img \
  --frames 60 --composite --screenshot frame.png --record capture.avi --wav audio.wav
```

## See Also

- [Hardware Architecture](ARCHITECTURE.md)
- [ROMs, MiSTer OSD & Hard Disk Setup](ROM_AND_STORAGE.md)
