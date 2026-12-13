# Mindset MiSTer — Project TODO & Roadmap

[← Back to README](../Readme.md)

Tracking remaining verification, hardware expansion, software compatibility, and MiSTer DE10-Nano bring-up tasks.

## BIOS & System Variants

- [ ] **Mindset 2 (M2000 / Mindset II) BIOS compatibility**
  - Research and verify Mindset 2 BIOS ROM differences vs. M1001 v1.7 (POST checks, memory sizing, System MCU handshakes, and video/production-module registers).
  - Add optional **512 KB System RAM** support (if required by Mindset 2 BIOS, using DE10-Nano SDRAM or BRAM budget evaluation) and optional **8 MHz 80186** pacing toggle.
- [ ] **Earlier M1001 BIOS revisions**
  - Test v1.0 / v1.3 / v1.5 M1001 BIOS dumps (if available) to ensure POST, timer calibration, and System Configuration work across revisions.

## Storage & Boot Verification

- [x] **Verify standalone `C:` hard disk boot (no floppy in `A:`)**
  - Verified live cold-booting directly from `C:` (no `--floppy-a`) under M1001 BIOS v1.7 with both Cart 1 **v1.02** and **X217 (`x1.27`)**, and full standalone MS-DOS 2.11Z boot to `C>` running `1410SAME.EXE` (`"Disk INT-13 Trap For Xebec Firmware Prom Installed"`).
  - Note: Keep bootable MS-DOS 2.11Z FAT12 partitions `<= 480` cylinders (~16 MB, 4 KB clusters) so `HFORMAT`'s VBR does not overwrite `0000:7C00` while loading `MSDOS.SYS`.
- [ ] **Verify all SASI drive geometries end-to-end**
  - Test Type 0 (`10 MB` ST-412, including standard `FORMAT C: /S`), Type 2 (`20 MB` HH-725 with `HFORMAT C: /S`), and Type 3 (`57 MB`) under MS-DOS.
- [ ] **Real-world Front Cartridge ROM & NVRAM testing**
  - Test additional Mindset front cartridge dumps in Cart 1 (`0x80000`) and Cart 2 (`0xC0000`), including bootable cartridges and hybrid/pure NVRAM persistence (`--cart1-nvram-file` / `--cart2-nvram-file`).

## DE10-Nano MiSTer FPGA Bring-Up

- [ ] **Quartus Prime 17.0.2 `.rbf` build & resource check**
  - Compile [`Mindset.qpf`](../Mindset.qpf) in Intel Quartus Prime 17.0.2 and verify clean M10K BRAM inference (~85% utilization) and `28.636363 MHz` timing closure with [`Mindset.sdc`](../Mindset.sdc).
- [ ] **MiSTer SD-backed NVRAM save/restore**
  - Wire `bk_load` / `bk_save` in [`Mindset.sv`](../Mindset.sv) so System MCU 32-byte NVRAM (and optional Cart 1/2 NVRAM) automatically persist to the MiSTer SD card across power cycles.
- [ ] **Physical DE10-Nano hardware testing**
  - Verify HDMI & analog RGB/composite output, MiSTer `hps_io` live RTC sync, USB keyboard/mouse/gamepad input, audio quality, and SD-mounted floppies (`A:`/`B:`), SASI hard disk (`C:`), and cartridges (`Cart 1`/`Cart 2`).

## Software & Peripheral Compatibility

- [ ] **Broader Mindset software testing**
  - Test classic Mindset graphics & creative titles (**Lumena**, **4-Point Graphics**, **Time Arts**, **Art Designer**, Mindset demos) and verify running them directly from `C:`.
- [ ] **Stereo Sound Module verification**
  - Test Slot 0 Stereo Sound (`--stereo`, ID `0x13`) with stereo-aware Mindset software and verify L/R channel separation and filter balance.
- [ ] **RS-232 Serial Module end-to-end testing**
  - Test Slot 1 INS8250 RS-232 (`--rs232-tcp <port>` + `INT0` IRQ) with Mindset terminal/comms programs and `libmindset_rs232`.
- [ ] **NTSC composite color calibration**
  - Compare `--composite` / `--ntsc-hue` artifact colors and CRT gamma against real 1984 Mindset composite video captures.

## Simulator & Automation

- [x] **Automated standalone `C:` boot regression test**
  - Added `test_sasi_standalone_c_boot_and_1410same_sequence` in [`sim/tests/test_top_frame.py`](../sim/tests/test_top_frame.py) and `1410SAME.EXE` SASI sequence check in [`sim/tests/test_sasi_hd.py`](../sim/tests/test_sasi_hd.py).
- [x] **SDL2 GUI quality-of-life (Dear ImGui overlay)**
  - Added Dear ImGui (`SDL_Renderer2`) menu bar, live front-panel LEDs, runtime Floppy `A:`/`B:` mount/eject/swap, live video/NTSC/audio/debug-log controls, and status toasts (`Ctrl+Shift+O`).
  - Optional future polish: native OS file picker dialog and runtime Cart 1/2 image switching.
