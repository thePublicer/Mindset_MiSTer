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

MiSTer FPGA port of the **1984 Mindset M1001 & 1986 Mindset II (M1500)** Personal Computers (Intel 80186 + custom VDP/GCP graphics hardware + MCS-48/UPI-41 auxiliary microcontrollers + Intel `i8272A` floppy controller + IBM PC I/O trap + optional Stereo Sound, RS-232, and SASI Hard Disk modules), referencing MAME's `src/mame/misc/mindset.cpp` driver.

## Project Status

**Current stage:** Core RTL supports both **M1001 (`256 KB` RAM / `32 KB` VRAM / `32 KB` BIOS v1.7)** and **Mindset II (`512 KB` DE10-Nano DDR3 RAM / `128 KB` VRAM / `64 KB` BIOS v2.10)** and is **playable in real-time Verilator SDL2 simulation** (video, audio, floppy, SASI hard disk, ROM/NVRAM cartridges, battery-backed System NVRAM/RTC, RS-232 TCP/loopback serial, keyboard, mouse, and joystick), with **79 automated tests** passing across Linux and macOS CI. Hardware synthesis and verification on a physical **DE10-Nano MiSTer FPGA** are the next milestone.

| Area | Status | Notes |
| --- | :---: | --- |
| **80186 CPU & Integrated PCB** | Verified (Sim) | Full `s80x86` 80186 ISA + PCB timers/PIC/DMA (incl. unsynchronized DMA bus hold); authentic `6.000 MHz` pacing passes M1001 v1.7 & Mindset II v2.10 **System Timer Test** |
| **VDP & GCP Graphics Blitter** | Verified (Sim) | All native 200/400-line & IBM-interleaved modes, `32/128 KB` VRAM (`0xA0000–0xBFFFF`, port `0x8200` + `wreg=5` `[11]` flip), 16×9-bit palette, bit-shifted ROP blitter, per-pixel hardware collision detection & GCP IRQ (`0x8340` IRST / `INT3`), real-machine-calibrated NTSC composite preview |
| **Memory (`256/512 KB` System RAM)** | Verified (Sim) | Auto-sized M1001 (`256 KB`) & Mindset II (`512 KB`), mapped to DE10-Nano HPS DDR3 (`0x3000_0000`) via [`mindset_ddram.sv`](rtl/mindset_ddram.sv) |
| **Sound (`i8042` + Stereo Module)** | Verified (Sim) | Exact `12.000 MHz` Sound MCU clock, 4-voice TDM synthesis, `64`-tick boxcar + 6th-order Butterworth SVF reconstruction LPF + `14.6 Hz` DC blocker, and System MCU `P2[5]` on-board beeper (`2400 Hz` default) |
| **System & Input MCUs** | Verified (Sim) | System `i8042` (`7.159 MHz`, battery-backed 32-byte NVRAM + live BCD RTC auto-boot + MiSTer SD `VD3` save/autosave) & Keyboard `i8749` (`6.000 MHz`); full PS/2 keyboard, selectable Mouse Port `A`/`B`, and joystick |
| **Floppy Controller (`i8272A`)** | Verified (Sim) | Dual virtual drives (`A:`/`B:`), 160 KB–1.44 MB raw `.IMG`/`.DSK` with persistent write-back (incl. Vyper, Odesta Chess 7.0 & GW-BASIC copy-protection) + `.IMD` decoding (incl. mixed-sector `128–1024 B` & custom `(C,H,R,N)` IDs via `MINDIMD1`) |
| **SASI Hard Disk (Xebec S1410A)** | Verified (Sim) | Slot 2 (`0x8100–0x813F`, ID `0xEF`) on MiSTer `VD2` (`C:`): full Xebec `104683D` command set, auto-detects 10 MB ST-412, 20 MB HH-725 & 57 MB drives; DMA1 R/W + write-back |
| **CompactFlash Module** | Verified (Sim) | Slot 4 (`0x8180–0x81BF`, ID `0x9D`) on MiSTer `VD4`: not a historical module; XT-CF registers for the [XTIDE Universal BIOS](https://github.com/thePublicer/XTIDE_Mindset) cartridge |
| **Front Cartridge Slots (Cart 1 & 2)** | Verified (Sim) | Up to `128 KB` Left (`0x80000–0x9FFFF`) & Right (`0xC0000–0xDFFFF`) ROM (DDR3-backed on DE10-Nano, incl. multi-EPROM cartridges like Video Titler v1.06 & Hard Disk BIOS v1.02) plus pure/4 KB hybrid NVRAM (`0x90000`/`0xD0000`) |
| **IBM PC I/O Trap & RS-232** | Verified (Sim) | IBM PC trap (`0x0000–0x7FFF`, writes → `INT0`, reads → `NMI` + `DHLT`), Slot 1 INS8250 RS-232 wired to 80186 `INT0`, plus simulator TCP (`--rs232-tcp`) & loopback (`--rs232-loopback`) bridge |
| **Software Tested (Sim)** | Working | **M1001 v1.7** + **Hard Disk BIOS v1.02** (`C:` boot), **Mindset II v2.10** (`512 KB` RAM / `128 KB` VRAM / built-in SASI `C:` boot), **MS-DOS**, **Mindset GW-BASIC**, **Vyper**, and **Odesta Chess 7.0** |
| **Automated CI Suite** | Passing | `Verilator -Wall` lint + **61 `cocotb`** unit/system tests + **27 `pytest`** end-to-end tests on Linux & macOS |
| **DE10-Nano MiSTer Build** | Pending | Quartus Prime 17.0.2 `.rbf` compilation, timing closure, and physical MiSTer FPGA hardware testing |

## Quick Start

### Verilator SDL2 Simulator (Linux, macOS & Windows MSYS2)

```bash
# Build simulator optimized for interactive speed
make -C sim clean && make -C sim sim TRACE=0

# Launch real-time SDL2 window (auto-boots with live host clock; use --nvram to save Setup changes)
./sim/build/Vmindset_top --gui --scale 2 \
  --bios boot.rom \
  --floppy-a dos.img \
  --nvram mindset.nvram
```

> Open **Mindset System Configuration** anytime via **`F11`**, **`Alt+F11`**, **`Ctrl+Shift+B`**, or at launch with **`--setup`**. Exit Setup with **`Alt+F12`** or **`Ctrl+Shift+A`**.

### MiSTer FPGA

1. Build the **38 KB M1001** or **70 KB Mindset II** `boot.rom` (see [ROM & Storage Setup](docs/ROM_AND_STORAGE.md)) and place it at `/media/fat/games/Mindset/boot.rom`.
2. Mount `.IMG`/`.DSK` floppies, optional `.HDV` SASI hard disk images (`C:`), CompactFlash card images (with the XTIDE Universal BIOS cartridge), or front cartridges (`Cart 1`/`Cart 2`) from the MiSTer OSD.

## Documentation

| Guide | Contents |
| --- | --- |
| [**Hardware Architecture**](docs/ARCHITECTURE.md) | 80186 CPU & PCB, DDR3 System RAM adapter, VDP (32/128 KB VRAM) & GCP blitter, `i8042`/`i8749` MCUs, storage/expansion slots, clocks, and memory map |
| [**ROMs, MiSTer OSD & Storage**](docs/ROM_AND_STORAGE.md) | 38 KB M1001 & 70 KB Mindset II `boot.rom` assembly, MiSTer OSD options (incl. Machine Profile), SASI Hard Disk (`C:`) image creation & `FDISK`/`HFORMAT` guide, CompactFlash card, and NVRAM/RTC |
| [**Simulator, Controls & Testing**](docs/SIMULATOR.md) | Linux/macOS/Windows setup, interactive SDL2 GUI, System Config access (`F11` / `Alt+F11` / `Ctrl+Shift+B` / `--setup`), full CLI reference (`--mindset2`/`--m1001`), hotkeys, and automated test suite |
| [**Project TODO & Roadmap**](docs/todo.md) | Completed Mindset II & standalone `C:` boot milestones plus remaining DE10-Nano Quartus, MiSTer SD NVRAM, and software verification checklist |

## Quartus Build (DE10-Nano)

Open `Mindset.qpf` in **Intel Quartus Prime 17.0.2** (standard MiSTer build toolchain) and compile to generate `output_files/Mindset.rbf`.
