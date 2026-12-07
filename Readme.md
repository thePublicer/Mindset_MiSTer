# 1984 Mindset Personal Computer for MiSTer FPGA

<p align="center">
  <a href="https://github.com/thePublicer/Mindset_MiSTer/actions/workflows/sim.yml">
    <img src="https://github.com/thePublicer/Mindset_MiSTer/actions/workflows/sim.yml/badge.svg" alt="Simulation &amp; Verification" />
  </a>
</p>

<p align="center">
  <img src="docs/mindset_computer.jpg" alt="1984 Mindset M1001 Personal Computer with dual 5.25-inch floppy expansion unit, keyboard, and mouse" width="640" />
  <br />
  <em>1984 Mindset M1001 Personal Computer designed by Robert Brunner — main system unit with dual ROM cartridge bays, stacked dual 5.25" floppy expansion module, keyboard, and mouse. (Public domain, August 1984 Byte Magazine / Wikimedia Commons)</em>
</p>

MiSTer FPGA port of the **1984 Mindset Personal Computer** (Intel 80186 + custom VDP/GCP graphics hardware + MCS-48/UPI-41 auxiliary microcontrollers + Intel `i8272A` floppy controller + IBM PC I/O trap + optional Stereo Sound & RS-232 modules), referencing MAME's `src/mame/misc/mindset.cpp` driver.

## Project Status

**Current stage:** Core RTL is feature-complete and **playable in real-time Verilator SDL2 simulation** (video, audio, floppy, SASI hard disk, ROM/NVRAM cartridges, battery-backed System NVRAM/RTC, RS-232 TCP/loopback serial, keyboard, mouse, and joystick), with **42 automated tests** passing across Linux, macOS, and Windows CI. Hardware synthesis and verification on a physical **DE10-Nano MiSTer FPGA** are the next milestone.

| Area | Status | Notes |
| --- | :---: | --- |
| **80186 CPU & Integrated PCB** | Verified (Sim) | Full `s80x86` 80186 ISA + PCB timers/PIC/DMA (incl. unsynchronized DMA bus hold); authentic `6.000 MHz` pacing (`15`-clock `LOOP`) passes BIOS v1.7 **System Timer Test** on first boot |
| **VDP & GCP Graphics Blitter** | Verified (Sim) | All native 200/400-line & IBM-interleaved modes, 16×9-bit palette, bit-shifted ROP blitter (incl. unaligned preload blits), optional NTSC composite artifact/gamma preview in simulator |
| **Sound (`i8042` + Stereo Module)** | Verified (Sim) | Exact `12.000 MHz` Sound MCU clock, 4-voice TDM synthesis, multiplier-free 4-pole analog reconstruction LPF (`375 kHz`), pitch & tempo verified against real Mindset hardware recordings |
| **System & Input MCUs** | Verified (Sim) | System `i8042` (`7.159 MHz`, battery-backed 32-byte NVRAM + live BCD RTC auto-boot) & Keyboard `i8749` (`6.000 MHz`); full 11×9 PS/2 keyboard matrix, PS/2 mouse, and joystick |
| **Floppy Controller (`i8272A`)** | Verified (Sim) | Dual virtual drives (`A:`/`B:`), 160 KB–1.44 MB raw `.IMG`/`.DSK` (incl. Vyper Track 0 Sector 12, Odesta Chess 7.0 Track 0 `0x82`/`0x83`, and GW-BASIC Track 40 `0x90` copy-protection) + direct `.IMD` decoding in simulator |
| **SASI Hard Disk (Xebec S1410)** | Verified (Sim) | Slot 2 (`0x8100–0x813F`, ID `0xEF`) SASI adapter + Xebec S1410 controller on MiSTer `VD2` (`C:`): auto-detects 10 MB ST-412, 20 MB Microscience HH-725, and 57 MB geometries; 80186 DMA1 sector R/W + persistent write-back |
| **Front Cartridge Slots (Cart 1 & 2)** | Verified (Sim) | Left (`0x80000–0x8FFFF`, 64 KB) & Right (`0xC0000–0xCFFFF`, 32 KB) ROM / pure NVRAM + 4 KB hybrid NVRAM (`0x90000`/`0xD0000`); flat `.ROM`/`.BIN` or split LO/HI EPROMs (incl. Mindset Hard Disk BIOS v1.02) |
| **IBM PC I/O Trap & RS-232** | Verified (Sim) | IBM PC hardware trap (`0x0000–0x7FFF`), Slot 1 INS8250 RS-232 module wired to 80186 `INT0` IRQ, plus simulator TCP (`--rs232-tcp`) & loopback (`--rs232-loopback`) bridge |
| **Software Tested (Sim)** | Working | Mindset v1.7 BIOS POST & System Configuration utility, **Mindset Hard Disk BIOS v1.02** (`C:` boot), **MS-DOS**, **Mindset GW-BASIC** (Track 40 `R=0x90` master disk check), **Vyper** (1984 Synapse Software — boot, 3D/cockpit graphics, and 4-voice soundtrack), and **Odesta Chess 7.0** (copy-protected `.IMD`/`.IMG` loader) |
| **Automated CI Suite** | Passing | `Verilator -Wall` lint + **34 `cocotb`** unit/system tests + **8 `pytest`** end-to-end frame/audio/NVRAM/SASI/RS-232/cart/SDL2 tests on Linux, macOS & Windows |
| **DE10-Nano MiSTer Build** | Pending | Quartus Prime 17.0.2 `.rbf` compilation, timing closure, and physical MiSTer FPGA hardware testing |
| **Planned Enhancements** | Planned | MiSTer SD-backed NVRAM save/restore; broader software testing (Lumena, 4-Point Graphics, Stereo Sound & RS-232 titles) |

## Hardware Architecture

- **Main CPU**: [`s80x86`](rtl/s80x86/README.md) Intel 80186-ISA SystemVerilog CPU core (full 80186 ISA including exceptions, traps, hardware errata, signed `IMUL` CF/OF behavior, undocumented `SETALC`, and authentic `6.000 MHz` execution pacing matching real 80186 branch/`LOOP` timing)
- **Integrated 80186 Peripheral Control Block** (`rtl/i80186_pcb.sv`): Relocatable PCB (`RELREG`), Programmable Interrupt Controller (Timers, DMA0/1, `INT0`–`INT3`), 3× 16-bit Timers (`1.5 MHz`), 2-channel bus-master DMA (`Mem`/`IO`, 8/16-bit aligned & unaligned, synchronized & unsynchronized bursts), Chip-Selects
- **Custom Graphics Hardware**:
  - **Video Display Processor (VDP)** (`rtl/mindset_vdp.sv`, `0x8320–0x8323`): 16×9-bit RGB palette, all native 200/400-line & IBM-layout (`0x2000`-interleaved) bitmap modes, bank switching, progressive `752×480 @ 59.94 Hz` (640×400 active window), VBlank (`INT1`) & scanline (`INT2`) interrupts
  - **Graphics Co-Processor / Blitter (GCP)** (`rtl/mindset_gcp.sv`, `0x8300–0x8301`): Bus-master mailbox/descriptor blitter supporting Pattern Fill, Fast Word Copy, and General Bit-Shifted ROP Blit (8 ROPs, read/write masks, 1/2/4/8 bpp transparency, and full unaligned preload shifting)
- **Auxiliary Microcontrollers** (`rtl/mcs48_upi41.sv`, exact 15-clock machine cycles):
  - **System MCU** (`i8042`, `0x8280–0x8283`, `7.159 MHz`): Front-panel LEDs, Module ID mode (`P2[6]`), `INT3` (`P2[7]`), Keyboard serial RX (`T0`), FDC IRQ sense (`T1`)
  - **On-board Sound MCU** (`i8042`, `0x82A0–0x82A3`, **`12.000 MHz`**) + **Optional Stereo Sound Module** (`rtl/mindset_sound.sv`, Slot 0 `0x8080–0x80BF`, ID `0x13`): Dual signed 16-bit multiplying DACs with a multiplier-free 4-pole cascaded RC analog reconstruction low-pass filter (`375 kHz` sample rate, ~`-57 dB` attenuation at the ~9.6 kHz 4-voice TDM carrier)
  - **Keyboard / Mouse / Joystick MCU** (`i8749`, `rtl/mindset_kbd.sv`, `6.000 MHz`): Full 11×9 PS/2 keyboard matrix, nibble-latched PS/2 mouse deltas/buttons, and MiSTer joystick mapping
- **Storage & Expansion**:
  - **Intel `i8272A` (µPD765A) Floppy Disk Controller** (`rtl/i8272_fdc.sv`, `0x8050–0x8062`): Dual virtual drives (`Floppy A:` / `Floppy B:`) via MiSTer `hps_io` (`VD0`/`VD1`, `BLKSZ=2`), auto-detecting single-sided (160/180 KB, Vyper Track 0 10-sector / Sector 12, and Odesta Chess 7.0 Track 0 high-bit `0x82`/`0x83` sector IDs) and double-sided (320/360/720 KB, GW-BASIC `369,664`-byte 360 KB + Track 40 `R=0x90`, 1.2/1.44 MB) raw `.IMG`/`.DSK` images (plus direct ImageDisk `.IMD` decoding in the Verilator simulator)
  - **Optional SASI Hard Disk Module** (`rtl/mindset_sasi_hd.sv`, Slot 2 `0x8100–0x813F`, ID `0xEF`): Mindset SASI expansion adapter + Xebec S1410 controller on MiSTer `hps_io` (`VD2`, `Hard Disk C:`), auto-detecting Type 0 (`306×4×17` 10 MB ST-412), Type 2 (`612×4×17` 20 MB Microscience HH-725), and Type 3 (`841×8×17` 57 MB) geometries with 80186 DMA1 sector transfers
  - **IBM PC Hardware I/O Trap** (`rtl/mindset_iotrap.sv`, `0x0000–0x7FFF`, `0x8040` DMA1 FIFO, `0x8044`/`0x804C` enable/disable, `0x8048` IRQ clear)
  - **Optional RS-232 Serial Module** (`rtl/mindset_rs232.sv`, Slot 1 `0x80C0–0x80FF`, ID `0x73`/`0xF3`): INS8250-compatible UART wired to 80186 `INT0` IRQ and MiSTer `UART_*` (plus TCP/loopback bridge in simulator)
  - **Dual Front Cartridge Slots**: Left Cart 1 (`0x80000–0x8FFFF` 64 KB ROM/NVRAM + `0x90000` 4 KB hybrid NVRAM) and Right Cart 2 (`0xC0000–0xCFFFF` 32 KB ROM/NVRAM + `0xD0000` 4 KB hybrid NVRAM)
- **Clocks** (`rtl/mindset_clocks.sv`): Single `28.636363 MHz` (`315/11 MHz` exact integer-N PLL) master clock with exact clock enables (`14.318 MHz`, `12.000 MHz`, `8.000 MHz`, `7.159 MHz`, `6.000 MHz`)
- **On-Chip Memory Map** (~85% DE10-Nano M10K BRAM, zero SDRAM required):
  - `0x00000–0x3FFFF`: 256 KB System RAM
  - `0x80000–0x9FFFF`: Cart 1 (Left) 64 KB ROM/NVRAM + 4 KB Hybrid NVRAM
  - `0xB8000–0xBFFFF`: 32 KB Dual-Port Video RAM
  - `0xC0000–0xDFFFF`: Cart 2 (Right) 32 KB ROM/NVRAM + 4 KB Hybrid NVRAM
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
- **Mount Hard Disk C:** (`HDV` / `IMG` raw 10 MB / 20 MB HH-725 / 57 MB SASI hard disk images)
- **Load Cart 1 (Left) / Cart 2 (Right):** (`ROM` / `BIN` front cartridge images, e.g. Mindset Hard Disk BIOS v1.02)
- **Hardware** *(optional expansion modules default to Disabled; System NVRAM defaults to Battery / Auto-Boot)*: Stereo Sound Module (Disabled/Enabled), RS-232 Serial Module (Disabled/Enabled), SASI Hard Disk (Disabled/Enabled), Cart 1 NVRAM (Disabled/Enabled), Cart 2 NVRAM (Disabled/Enabled), System NVRAM (`Battery (Auto-Boot)` / `Power Fail`)
- **Audio & Video**: Aspect ratio (Original 4:3, Full Screen, Custom), Integer Scaling (`video_freak`), Scanlines (None/25%/50%/75%), Stereo Mix (None/25%/50%/100%), Gamma Correction (`video_mixer`)

## Hard Disk Images (`C:`)

The Slot 2 SASI Hard Disk module auto-detects the Mindset Hard Disk BIOS v1.02 drive geometry from the raw `.hdv` / `.img` file size:

| Drive Type | Geometry (C × H × S × 512 B) | Exact Size (Bytes) | Auto-Detect Range | Notes |
| --- | --- | ---: | --- | --- |
| **Type 0** (ST-412 10 MB) | `306 × 4 × 17 × 512` | `10,653,696` | `≤ 12 MB` | Classic 10 MB MFM drive |
| **Type 2** (Microscience HH-725 20 MB) | `612 × 4 × 17 × 512` | `21,307,392` | `12 MB – 30 MB` | Recommended Mindset 20 MB drive |
| **Type 3** (57 MB) | `841 × 8 × 17 × 512` | `58,560,512` | `> 30 MB` | Large SASI drive (DOS 2.x/3.x partition max is 16–32 MB) |

Create a blank 20 MB HH-725 raw image:
```bash
# Linux / macOS
truncate -s 21307392 hh725_20mb.hdv
# (or: dd if=/dev/zero of=hh725_20mb.hdv bs=512 count=41616)

# Windows (PowerShell / cmd)
fsutil file createnew hh725_20mb.hdv 21307392

# Any OS with Python 3
python3 -c 'open("hh725_20mb.hdv", "wb").truncate(612 * 4 * 17 * 512)'
```
Then boot with the Hard Disk BIOS v1.02 cartridge in Cart 1 (`--cart1-lo Mindset-HardDisk-Cart-LO-U3-27C64-A900.bin --cart1-hi Mindset-HardDisk-Cart-HI-U1-27C64-0375.bin`), `--hd hh725_20mb.hdv`, and an MS-DOS boot floppy (`--floppy-a dos.imd`). With `1. Cart 1` first in System Configuration `Program Load Priority` (the default), `Hard Disk BIOS Installed. Version 1.02` initializes `INT 13h` before booting MS-DOS (allow ~24 s Mindset-time cold spin-up / ~6 s warm `Ctrl+Alt+Del` probe for the SASI scan to print `Fixed disk 0 has 1 drives.`), then run `FDISK` → reboot → **`HFORMAT C: /S`** (note: standard Mindset `FORMAT.COM` has a 16-bit signed-divide bug above 16 MB; use `HFORMAT.COM` for 20 MB drives).

## Simulation & Verification (Linux, macOS & Windows)

The simulation and verification suite supports **Linux**, **macOS** (Apple Silicon & Intel via Homebrew), and **Windows** (native **MSYS2 UCRT64** or **WSL2**). `libpng` is auto-detected via `pkg-config` and falls back to a built-in zero-dependency PNG writer when unavailable (`USE_LIBPNG=0`).

| Platform | Verilator Lint (`-Wall`) | Headless C++ Simulator (`Vmindset_top`) | End-to-End Frame, Audio, NVRAM, SASI, RS-232 & SDL2 Tests (`pytest`) | Subsystem Unit Tests (`cocotb` VPI) |
| --- | :---: | :---: | :---: | :---: |
| **Linux** (Ubuntu / Debian) | Yes | Yes | Yes (8 tests) | Yes (34 tests) |
| **macOS** (Apple Silicon & Intel) | Yes | Yes | Yes (8 tests) | Yes (34 tests) |
| **Windows** (Native MSYS2 UCRT64) | Yes | Yes (`.exe`) | Yes (8 tests) | Use WSL2\* |
| **Windows** (WSL2) | Yes | Yes | Yes (8 tests) | Yes (34 tests) |

*\*Upstream `cocotb` only compiles its Verilator VPI bridge (`libcocotbvpi_verilator`) on POSIX platforms; native Windows MSYS2 runs full Verilator linting, builds `Vmindset_top.exe`, and executes all 8 end-to-end 80186/VDP/GCP/Sound/NVRAM/SASI/RS-232/Cart/SDL2 `pytest` tests.*

### Linux (Ubuntu / Debian) & Windows WSL2

```bash
sudo apt-get install -y verilator libpng-dev libsdl2-dev pkg-config python3-venv
python3 -m venv .venv && source .venv/bin/activate
pip install "cocotb<2" pytest pillow   # use `cocotb` (2.x) if Verilator >= 5.036

# Run full verification suite (lint + all 42 unit/system/frame/audio/NVRAM/SASI/RS-232/cart/SDL2 tests)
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

When SDL2 is installed (`USE_SDL2=auto`), `Vmindset_top` includes a real-time SDL2 window (`752×480` RGB24 with optional live NTSC composite preview), 48 kHz stereo PCM audio output from the Mindset sound MCUs, and live keyboard, mouse, and gamepad/joystick input:

```bash
# Build simulator optimized for interactive speed (TRACE=0 disables VCD overhead)
make -C sim clean && make -C sim sim TRACE=0

# Launch real-time SDL2 window with Mindset ROMs and a boot floppy (.img, .dsk, or .imd)
# (On Windows MSYS2, run ./sim/build/Vmindset_top.exe)
./sim/build/Vmindset_top --gui --scale 2 \
  --bios boot.rom \
  --floppy-a dos.img
```

> **Automatic Boot & System Configuration (`F11`)**: By default, the System `i8042` MCU's 32-byte battery-backed NVRAM and live Real-Time Clock are pre-initialized (`Program Load Priority: 1. Cart 1 | 2. Cart 2 | 3. Disk`, host clock synced), so the Mindset skips the red `Power Fail` halt and boots directly into Cart 1 / Cart 2 / Disk. Press **`F11`** anytime during boot to open **Mindset System Configuration**, pass `--nvram sys.nvram` to persist Setup changes across runs, or pass `--power-fail` to emulate dead NVRAM batteries (press `Alt+F12` or `Ctrl+Shift+A` to exit Setup).

**Simulator Options & SDL2 Controls**:
- `--gui` (or `--sdl`): Open real-time SDL2 video/audio/input window
- `--scale <N>`: Initial integer window scale (resizable with aspect lock)
- `--composite` (or `--ntsc`) / `--ntsc-hue <deg>`: Enable optional NTSC composite color-artifact & CRT gamma preview filter (default hue `0°`)
- `--nvram <file>` / `--power-fail`: Persist the System `i8042` MCU's 32-byte battery-backed NVRAM (`RAM[0x20–0x3F]`) to `<file>` across sessions, or disable battery-backed NVRAM (`--power-fail`) to show the authentic Mindset `Power Fail` System Configuration menu on cold boot
- `--stereo` / `--rs232` / `--sasi` *(all disabled by default)*: Enable optional Slot 0 Stereo Sound, Slot 1 RS-232 Serial, or Slot 2 SASI Hard Disk modules (`--no-stereo`, `--no-rs232`, `--no-sasi` explicitly force them off; `--rs232-loopback`/`--rs232-tcp` auto-enable RS-232 and `--hd` auto-enables SASI)
- `--no-audio` / `--audio-rate <Hz>`: Mute/disable live audio or select sample rate (default `48000`)
- `--wav <out.wav>`: Record 48 kHz 16-bit stereo PCM audio output to a WAV file
- `--mouse-grab`: Capture mouse on startup
- `--floppy-a <file>` / `--floppy-b <file>`: Mount raw `.IMG`/`.DSK` or ImageDisk `.IMD` floppy images
- `--hd <file>` / `--hd-ro`: Mount a raw `.HDV`/`.IMG` SASI hard disk image as Drive `C:` (auto-enables Slot 2 SASI; auto-detects 10 MB ST-412 / 20 MB HH-725 / 57 MB; persists writes on exit unless `--hd-ro`)
- `--cart1 <file>` / `--cart1-lo <lo> --cart1-hi <hi>` / `--cart1-nvram`: Load Left Cart 1 (`0x80000`, up to 64 KB flat or split even/odd EPROMs) and/or enable writable NVRAM (`0x80000` pure or `0x90000` 4 KB hybrid)
- `--cart2 <file>` / `--cart2-lo <lo> --cart2-hi <hi>` / `--cart2-nvram`: Load Right Cart 2 (`0xC0000`, up to 32 KB flat or split even/odd EPROMs) and/or enable writable NVRAM (`0xC0000` pure or `0xD0000` 4 KB hybrid)
- `--rs232-loopback`: Auto-enable Slot 1 RS-232 and wire external loopback (`TXD→RXD`, `RTS→CTS`, `DTR→DSR`)
- `--rs232-tcp <port>` / `--rs232-baud <rate>`: Auto-enable Slot 1 RS-232 and bridge UART to a local TCP server (`127.0.0.1:<port>`, 8N1, default `9600` baud) for `nc` / `telnet` / terminal / serial-modem tools
- `--log-io`, `--log-fdc`, `--log-pcb`, `--log-vdp`, `--log-gcp`, `--log-snd`, `--log-rs232`, `--log-sasi`: Print subsystem I/O and diagnostic traces to stdout
- **Keyboard**: Mapped directly to the Mindset 11×9 matrix (`F11` = Sys Config, `F12` = Reset, `Left Super/Win` = Start, `Right Super/Win` = Break)
- **Mouse**: Click inside the window to capture mouse; press **Right Ctrl** (or **Ctrl+Shift+G**) to release
- **Gamepad / Joystick**: Hot-pluggable SDL2 GameController / USB Joystick mapped to Mindset Joystick (`D-Pad` / Left Stick + `A`/`X` = Button 1, `B`/`Y` = Button 2)
- **Simulator Hotkeys**: `Ctrl+Shift+A` (send `Alt-Reset` / `Alt+F12`), `Ctrl+Shift+C` (toggle `NTSC` composite / `RGB` output), `Ctrl+Shift+F` (fullscreen), `Ctrl+Shift+M` (mute audio), `Ctrl+Shift+R` (hard reset), `Ctrl+Shift+S` (save PNG snapshot), `Ctrl+Shift+X` (swap Floppy A ↔ B), `Ctrl+Shift+Q` (quit)

### Individual Targets & Headless CLI

```bash
# Lint all RTL with Verilator (-Wall)
make -C sim lint

# Build Verilator C++ simulator (supports ROMs, floppies, SASI HD, cartridges, RS-232, SDL2 GUI, NTSC preview, PNG/WAV capture, VCD traces)
make -C sim sim

# Run full verification suite (lint + 34 cocotb unit/system tests + 8 pytest frame/audio/NVRAM/SASI/RS-232/cart/SDL2 tests)
make -C sim test
```

Running headless (e.g. for automated screenshot, WAV audio, or VCD capture):
```bash
./sim/build/Vmindset_top \
  --bios boot.rom \
  --floppy-a dos.img \
  --frames 60 --composite --screenshot frame.png --wav audio.wav
```

## Quartus Build (DE10-Nano)

Open `Mindset.qpf` in **Intel Quartus Prime 17.0.2** (standard MiSTer build toolchain) and compile to generate `output_files/Mindset.rbf`.
