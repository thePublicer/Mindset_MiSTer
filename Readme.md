# 1984 Mindset Personal Computer for MiSTer FPGA

MiSTer FPGA port of the **1984 Mindset Personal Computer** (Intel 80186 + custom VDP/GCP graphics hardware + MCS-48/UPI-41 auxiliary microcontrollers + Intel `i8272A` floppy controller + IBM PC I/O trap + optional Stereo Sound & RS-232 modules), referencing MAME's `src/mame/misc/mindset.cpp` driver.

## Hardware Architecture

- **Main CPU**: [`s80x86`](rtl/s80x86/README.md) Intel 80186-ISA SystemVerilog CPU core (full 80186 ISA including exceptions, traps, hardware errata, and undocumented `SETALC`)
- **Integrated 80186 Peripheral Control Block** (`rtl/i80186_pcb.sv`): Relocatable PCB (`RELREG`), Programmable Interrupt Controller (Timers, DMA0/1, `INT0`–`INT3`), 3× 16-bit Timers (`1.5 MHz`), 2-channel bus-master DMA (`Mem`/`IO`, 8/16-bit aligned & unaligned), Chip-Selects
- **Custom Graphics Hardware**:
  - **Video Display Processor (VDP)** (`rtl/mindset_vdp.sv`, `0x8320–0x8323`): 16×9-bit RGB palette, all native 200/400-line & IBM-layout (`0x2000`-interleaved) bitmap modes, bank switching, progressive `752×480 @ 59.94 Hz` (640×400 active window), VBlank (`INT1`) & scanline (`INT2`) interrupts
  - **Graphics Co-Processor / Blitter (GCP)** (`rtl/mindset_gcp.sv`, `0x8300–0x8301`): Bus-master mailbox/descriptor blitter supporting Pattern Fill, Fast Word Copy, and General Bit-Shifted ROP Blit (8 ROPs, read/write masks, 1/2/4/8 bpp transparency)
- **Auxiliary Microcontrollers** (`rtl/mcs48_upi41.sv`, exact 15-clock machine cycles):
  - **System MCU** (`i8042`, `0x8280–0x8283`, `7.159 MHz`): Front-panel LEDs, Module ID mode (`P2[6]`), `INT3` (`P2[7]`), Keyboard serial RX (`T0`), FDC IRQ sense (`T1`)
  - **On-board Sound MCU** (`i8042`, `0x82A0–0x82A3`, `6.000 MHz`) + **Optional Stereo Sound Module** (`rtl/mindset_sound.sv`, Slot 0 `0x8080–0x80BF`, ID `0x13`): Dual signed 16-bit multiplying DACs
  - **Keyboard / Mouse / Joystick MCU** (`i8749`, `rtl/mindset_kbd.sv`, `6.000 MHz`): Full 11×9 PS/2 keyboard matrix, nibble-latched PS/2 mouse deltas/buttons, and MiSTer joystick mapping
- **Storage & Expansion**:
  - **Intel `i8272A` (µPD765A) Floppy Disk Controller** (`rtl/i8272_fdc.sv`, `0x8050–0x8062`): Dual virtual drives (`Floppy A:` / `Floppy B:`) via MiSTer `hps_io` (`VDNUM=2`, `BLKSZ=2`), auto-detecting 160/180/320/360/720 KB & 1.2/1.44 MB raw `.IMG`/`.DSK` images
  - **IBM PC Hardware I/O Trap** (`rtl/mindset_iotrap.sv`, `0x0000–0x7FFF`, `0x8040` DMA1 FIFO, `0x8048` IRQ clear)
  - **Optional RS-232 Serial Module** (`rtl/mindset_rs232.sv`, Slot 1 `0x80C0–0x80FF`, ID `0x73`/`0xF3`): INS8250-compatible UART wired to MiSTer `UART_*`
- **Clocks** (`rtl/mindset_clocks.sv`): Single `28.636363 MHz` (`315/11 MHz` exact integer-N PLL) master clock with exact clock enables (`14.318 MHz`, `7.159 MHz`, `6.000 MHz`, `8.000 MHz`)
- **On-Chip Memory Map** (~67% DE10-Nano M10K BRAM, zero SDRAM required):
  - `0x00000–0x3FFFF`: 256 KB System RAM
  - `0xB8000–0xBFFFF`: 32 KB Dual-Port Video RAM
  - `0xF8000–0xFFFFF`: 32 KB BIOS ROM

## ROM Setup (`boot.rom`)

Place a concatenated **38 KB** `boot.rom` in `/media/fat/games/Mindset/boot.rom` built from the MAME `mindset` ROM set:

| Offset | Size | ROM | MAME Filename | CRC32 |
| --- | --- | --- | --- | --- |
| `0x0000–0x7FFF` | 32 KB | Main BIOS (interleaved) | `1.7_lo.u60` (even) + `1.7_hi.u59` (odd) | `00474dc1` / `1434af10` |
| `0x8000–0x87FF` | 2 KB | System `i8042` MCU | `253002-001.u17` | `69da82c9` |
| `0x8800–0x8FFF` | 2 KB | Sound `i8042` MCU | `253006-001.u16` | `7bea5edd` |
| `0x9000–0x97FF` | 2 KB | Keyboard `i8749` MCU | `kbd_v3.0.bin` | `1c6aa433` |

Quick Python snippet to create `boot.rom`:
```bash
python3 -c '
lo = open("1.7_lo.u60", "rb").read()
hi = open("1.7_hi.u59", "rb").read()
bios = bytes(b for pair in zip(lo, hi) for b in pair)
out = bios + open("253002-001.u17", "rb").read() + open("253006-001.u16", "rb").read() + open("kbd_v3.0.bin", "rb").read()
assert len(out) == 0x9800
open("boot.rom", "wb").write(out)
'
```

## MiSTer OSD Options

- **Mount Floppy A: / B:** (`IMG` / `DSK` floppy disk images)
- **Hardware**: Stereo Sound Module (Enabled/Disabled), RS-232 Serial Module (Enabled/Disabled)
- **Audio & Video**: Aspect ratio (Original 4:3, Full Screen, Custom), Integer Scaling (`video_freak`), Scanlines (None/25%/50%/75%), Stereo Mix (None/25%/50%/100%), Gamma Correction (`video_mixer`)

## Simulation & Verification (Linux, macOS & Windows)

The simulation and verification suite supports **Linux**, **macOS** (Apple Silicon & Intel via Homebrew), and **Windows** (native **MSYS2 UCRT64** or **WSL2**). `libpng` is auto-detected via `pkg-config` and falls back to a built-in zero-dependency PNG writer when unavailable (`USE_LIBPNG=0`).

| Platform | Verilator Lint (`-Wall`) | Headless C++ Simulator (`Vmindset_top`) | End-to-End Frame & Blitter Tests (`pytest`) | Subsystem Unit Tests (`cocotb` VPI) |
| --- | :---: | :---: | :---: | :---: |
| **Linux** (Ubuntu / Debian) | Yes | Yes | Yes | Yes (22 tests) |
| **macOS** (Apple Silicon & Intel) | Yes | Yes | Yes | Yes (22 tests) |
| **Windows** (Native MSYS2 UCRT64) | Yes | Yes (`.exe`) | Yes | Use WSL2\* |
| **Windows** (WSL2) | Yes | Yes | Yes | Yes (22 tests) |

*\*Upstream `cocotb` only compiles its Verilator VPI bridge (`libcocotbvpi_verilator`) on POSIX platforms; native Windows MSYS2 runs full Verilator linting, builds `Vmindset_top.exe`, and executes the end-to-end 80186/VDP/GCP `pytest` frame tests.*

### Linux (Ubuntu / Debian) & Windows WSL2

```bash
sudo apt-get install -y verilator libpng-dev libsdl2-dev pkg-config python3-venv
python3 -m venv .venv && source .venv/bin/activate
pip install "cocotb<2" pytest pillow   # use `cocotb` (2.x) if Verilator >= 5.036

# Run full verification suite (lint + all 25 unit/system/frame/SDL2 tests)
make -C sim test
```

### macOS (Apple Silicon & Intel via Homebrew)

```bash
./sim/setup_macos.sh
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

### Interactive Real-Time SDL2 Simulator (Video, Audio & Input)

When SDL2 is installed (`USE_SDL2=auto`), `Vmindset_top` includes a real-time SDL2 window (`752×480` RGB24), 48 kHz stereo PCM audio output from the Mindset sound MCUs, and live keyboard, mouse, and gamepad/joystick input:

```bash
# Build simulator optimized for interactive speed (TRACE=0 disables VCD overhead)
make -C sim clean && make -C sim sim TRACE=0

# Launch real-time SDL2 window with Mindset ROMs, NVRAM persistence, and a boot floppy
# (On Windows MSYS2, run ./sim/build/Vmindset_top.exe)
./sim/build/Vmindset_top --gui --scale 2 \
  --bios boot.rom \
  --nvram mindset.nvram \
  --floppy-a dos.img
```

> **First Boot (`Mindset System Configuration` / `Power Fail`)**: Just like a real 1984 Mindset with fresh batteries, cold boot with empty System MCU NVRAM enters **Mindset System Configuration** showing `Power Fail` and `Program Load Priority: 1. Cart 1 | 2. Cart 2 | 3. Disk`. Press **`Alt+F12`** (or **`Ctrl+Shift+A`** if your OS intercepts `Alt+F12`) to save configuration to NVRAM and boot `dos.img` (or use `Return` / `Space` to put `Disk` first). When `--nvram mindset.nvram` is passed, subsequent launches remember your settings and boot straight from Floppy A:.

**SDL2 Options & Controls**:
- `--gui` (or `--sdl`): Open real-time SDL2 video/audio/input window
- `--scale <N>`: Initial integer window scale (resizable with aspect lock)
- `--nvram <file>`: Load/save the 128-byte battery-backed System `i8042` NVRAM
- `--no-audio` / `--audio-rate <Hz>`: Mute/disable audio or pick sample rate (default `48000`)
- `--mouse-grab`: Capture mouse on startup
- **Keyboard**: Mapped directly to the Mindset 11×9 matrix (`F11` = Sys Config, `F12` = Reset, `Left Super/Win` = Start, `Right Super/Win` = Break)
- **Mouse**: Click inside the window to capture mouse; press **Right Ctrl** (or **Ctrl+Shift+G**) to release
- **Gamepad / Joystick**: Hot-pluggable SDL2 GameController / USB Joystick mapped to Mindset Joystick (`D-Pad` / Left Stick + `A`/`X` = Button 1, `B`/`Y` = Button 2)
- **Simulator Hotkeys**: `Ctrl+Shift+A` (send `Alt-Reset` / `Alt+F12`), `Ctrl+Shift+F` (fullscreen), `Ctrl+Shift+M` (mute audio), `Ctrl+Shift+R` (hard reset), `Ctrl+Shift+S` (save PNG snapshot), `Ctrl+Shift+Q` (quit)

### Individual Targets & Headless CLI

```bash
# Lint all RTL with Verilator (-Wall)
make -C sim lint

# Build Verilator C++ simulator (supports ROMs, floppies, SDL2 GUI, PNG screenshots, VCD traces)
make -C sim sim

# Run full verification suite (lint + clocks + 80186 PCB + VDP + GCP + MCS-48/UPI-41 + Sound + Kbd + FDC + RS-232 + CPU + PNG/SDL2 frames)
make -C sim test
```

Running headless (e.g. for automated screenshot/VCD capture):
```bash
./sim/build/Vmindset_top \
  --bios boot.rom \
  --floppy-a dos.img \
  --frames 60 --screenshot frame.png
```

## Quartus Build (DE10-Nano)

Open `Mindset.qpf` in **Intel Quartus Prime 17.0.2** (standard MiSTer build toolchain) and compile to generate `output_files/Mindset.rbf`.
