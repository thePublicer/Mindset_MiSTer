# Hardware Architecture

[← Back to README](../Readme.md)

The Mindset MiSTer core implements both the **1984 Mindset M1001** and **1986 Mindset II (M1500)** Personal Computers in a single `28.636363 MHz` clock domain with exact subsystem clock enables. Moving System RAM (`256/512 KB`) into DE10-Nano HPS DDR3 via [`mindset_ddram.sv`](../rtl/mindset_ddram.sv) frees 256 M10K BRAM blocks (~59% on-chip M10K utilization with zero SDRAM required) while supporting the full Mindset II 512 KB RAM + 128 KB VRAM configuration.

## Subsystems

- **Main CPU**: [`s80x86`](../rtl/s80x86/README.md) Intel 80186-ISA SystemVerilog CPU core (full 80186 ISA including exceptions, traps, hardware errata, signed `IMUL` CF/OF behavior, undocumented `SETALC`, and authentic `6.000 MHz` execution pacing matching real 80186 branch/`LOOP` timing. `MUL`, `DIV`, multi-bit shifts, `INT`, `IRET` and `REP` string instructions take the clocks of Intel's data sheet; other short instructions keep a common budget of 5 clocks, plus 4 for each bus cycle)
- **System RAM & Cart ROMs (HPS DDR3)** (`rtl/mindset_ddram.sv`, `USE_EXT_RAM=1` on MiSTer): 64-bit Avalon-MM adapter mapping 1 MB Mindset physical space (`0x00000–0xFFFFF`: 256/512 KB System RAM, 128 KB Cart 1, and 128 KB Cart 2) to DE10-Nano DDR3 `0x3000_0000–0x300F_FFFF` with a 1-line write-through cache, byte-lane write enables, `ioctl_wait` cart download path, and clean soft/ioctl reset draining (simulation uses fast on-chip BRAM arrays when `USE_EXT_RAM=0`)
- **Integrated 80186 Peripheral Control Block** (`rtl/i80186_pcb.sv`): Relocatable PCB (`RELREG`, bit 15 makes `ESC` opcodes raise `INT 7`), Programmable Interrupt Controller (Timers, DMA0/1, `INT0`–`INT3`), 3× 16-bit Timers (`1.5 MHz`), 2-channel bus-master DMA (`Mem`/`IO`, 8/16-bit aligned & unaligned, synchronized & unsynchronized bursts; the interrupt at the end needs both `INT` and `TC`), Chip-Selects
- **Custom Graphics Hardware**:
  - **Video Display Processor (VDP)** (`rtl/mindset_vdp.sv`, `0x8320–0x8323`): 16×9-bit RGB palette, all native 200/400-line & IBM-layout (`0x2000`-interleaved) bitmap modes, double-buffered bank switching plus `wreg=5`/`rreg=5` bit 11 (`0x0800`) display-bank select (`0xB0000` vs. `0xB8000`) over `32/128 KB` VRAM (`0xA0000–0xBFFFF`), Mindset II port `0x8200` bit 0 (display reads `0xB0000–0xBFFFF` or, with 0, `0xA0000–0xAFFFF`; known only from the code of BIOS 2.10 and PC Paintbrush II, not checked on a real machine). With interlaced sync (`dispctrl[7]`) and halves that alternate every frame, both are woven into the progressive picture (even lines from `0xB0000`, odd lines from `0xA0000`), which gives 640×400 with 4 colors, progressive `752×480 @ 59.94 Hz` (640×400 active window), VBlank (`INT1`) & scanline (`INT2`) interrupts
  - **Graphics Co-Processor / Blitter (GCP)** (`rtl/mindset_gcp.sv`, `0x8300–0x8301`, `0x8340` IRST): Bus-master mailbox/descriptor blitter supporting Pattern Fill, Fast Word Copy, General Bit-Shifted ROP Blit (8 ROPs, read/write masks, 1/2/4/8 bpp transparency, full unaligned preload shifting, right-to-left copies with `mode[5]`; how the real chip does these is a guess from the BIOS packets), per-pixel hardware collision detection (`mode[7]`, `kmask`, `mode[10]` all-except mode), and GCP interrupt (`global_mode[1]` / collision → System MCU `P1[7]` + 80186 `INT3`, cleared by writes to `0x8340–0x835F`)
- **Auxiliary Microcontrollers** (`rtl/mcs48_upi41.sv`, exact 15-clock machine cycles):
  - **System MCU** (`i8042`, `0x8280–0x8283`, `7.159 MHz`): Front-panel LEDs, Module ID mode (`P2[6]`), active-low on-board beeper (`P2[5]`), GCP IRQ sense (`P1[7]`), `INT3` (`P2[7]`), Keyboard serial RX (`T0`), FDC IRQ sense (`T1`), plus **32-byte battery-backed NVRAM (`RAM[0x20–0x3F]`) & live BCD-to-binary RTC sync**
  - **On-board Sound MCU** (`i8042`, `0x82A0–0x82A3`, **`12.000 MHz`**) + **Optional Stereo Sound Module** (`rtl/mindset_sound.sv`, Slot 0 `0x8080–0x80BF`, ID `0x13`): Dual signed 16-bit multiplying DACs with a 64-tick boxcar anti-aliasing integrator (`187.5 kHz`), multiplier-free 6th-order Butterworth SVF reconstruction LPF (`fc ≈ 3.58 kHz`, ~`-49 dB` at the ~9.9 kHz TDM carrier), `14.6 Hz` AC-coupling DC blocker, and post-LPF saturating mix for the System MCU `P2[5]` buzzer (`2400 Hz` default)
  - **Keyboard / Mouse / Joystick MCU** (`i8749`, `rtl/mindset_kbd.sv`, `6.000 MHz`): Full 11×9 PS/2 keyboard matrix, nibble-latched PS/2 mouse deltas/buttons, and MiSTer joystick mapping with selectable **Port B / Port A** assignment (`mouse_port_a`)
- **Storage & Expansion**:
  - **Intel `i8272A` (µPD765A) Floppy Disk Controller** (`rtl/i8272_fdc.sv`, `0x8050–0x8062`): Dual virtual drives (`Floppy A:` / `Floppy B:`) via MiSTer `hps_io` (`VD0`/`VD1`, `BLKSZ=2`), auto-detecting single-sided (160/180 KB, Vyper Track 0 10-sector / Sector 12, and Odesta Chess 7.0 Track 0 high-bit `0x82`/`0x83` sector IDs), double-sided (320/360/720 KB, GW-BASIC `369,664`-byte 360 KB + Track 40 `R=0x90`, 1.2/1.44 MB), and mixed-sector `MINDIMD1` images (`128–1024 B` sectors `N=0..3` & arbitrary `(C,H,R,N)` IDs, automatically decoded from ImageDisk `.IMD` in the Verilator simulator)
  - **Optional SASI Hard Disk Module** (`rtl/mindset_sasi_hd.sv`, Slot 2 `0x8100–0x813F`, ID `0xEF`): Mindset SASI expansion adapter + Xebec S1410 controller on MiSTer `hps_io` (`VD2`, `Hard Disk C:`), auto-detecting Type 0 (`306×4×17` 10 MB ST-412), Type 2 (`612×4×17` 20 MB Microscience HH-725), and Type 3 (`841×8×17` 57 MB) geometries with 80186 DMA1 sector transfers
  - **Optional CompactFlash Module** (`rtl/mindset_cf.sv`, Slot 4 `0x8180–0x81BF`, ID `0x9D`): not a historical module; XT-CF registers (ATA registers on even ports, alternate status / device control at `+0x1C`) for the Mindset version of [XTIDE Universal BIOS](https://github.com/thePublicer/XTIDE_Mindset), on MiSTer `hps_io` (`VD4`). 8-bit PIO without interrupts or DMA, LBA28 and CHS, one sector per `READ/WRITE MULTIPLE` block
  - **IBM PC Hardware I/O Trap** (`rtl/mindset_iotrap.sv`, `0x0000–0x7FFF`, `0x8040` DMA1 FIFO, `0x8044`/`0x804C` enable/disable, `0x8048` IRQ/NMI clear): writes raise `INT0`, while reads also raise `NMI` (`INT 02h`) + 80186 `DHLT` once DMA1 drains the FIFO so trapped PC port reads return emulated values in `AX`
  - **Optional RS-232 Serial Module** (`rtl/mindset_rs232.sv`, Slot 1 `0x80C0–0x80FF`, ID `0x73`/`0xF3`): INS8250-compatible UART wired to 80186 `INT0` IRQ and MiSTer `UART_*` (plus TCP/loopback bridge in simulator)
  - **Dual Front Cartridge Slots**: Left Cart 1 (`0x80000–0x9FFFF`, up to 128 KB ROM or 64 KB pure NVRAM + `0x90000` 4 KB hybrid NVRAM) and Right Cart 2 (`0xC0000–0xDFFFF`, up to 128 KB ROM or 32 KB pure NVRAM + `0xD0000` 4 KB hybrid NVRAM); DDR3-backed on DE10-Nano
- **Clocks** (`rtl/mindset_clocks.sv`): Single `28.636363 MHz` (`315/11 MHz` exact integer-N PLL) master clock with exact clock enables (`14.318 MHz`, `12.000 MHz`, `8.000 MHz`, `7.159 MHz`, `6.000 MHz`)

## Memory Map

| Address Range | Size | Region |
| --- | ---: | --- |
| `0x00000–0x7FFFF` | 256 / 512 KB | System RAM (DE10-Nano DDR3 `0x3000_0000` on MiSTer; 256 KB M1001 / 512 KB Mindset II) |
| `0x80000–0x9FFFF` | up to 128 KB | Cart 1 (Left) ROM (DDR3 `0x3008_0000` on MiSTer), 64 KB Pure NVRAM (`0x80000–0x8FFFF`), or 4 KB Hybrid NVRAM (`0x90000`) |
| `0xA0000–0xBFFFF` | 32 / 128 KB | Dual-Port Video RAM (`0xB8000–0xBFFFF` M1001; `0xA0000–0xBFFFF` Mindset II, 4× 32 KB pages, port `0x8200` `[0]` picks the 64 KB half and VDP `wreg=5` `[11]` the 32 KB page in it that the display reads) |
| `0xC0000–0xDFFFF` | up to 128 KB | Cart 2 (Right) ROM (DDR3 `0x300C_0000` on MiSTer), 32 KB Pure NVRAM (`0xC0000–0xC7FFF`), or 4 KB Hybrid NVRAM (`0xD0000`) |
| `0xF0000–0xFFFFF` | 32 / 64 KB | Main BIOS ROM (auto-sized: 32 KB `0xF8000–0xFFFFF` M1001 / 64 KB `0xF0000–0xFFFFF` Mindset II) |

## Rear Expansion Slots

| Slot | I/O Range | Module ID | Module |
| :---: | --- | :---: | --- |
| Slot 0 | `0x8080–0x80BF` | `0x13` | Stereo Sound Module (`i8042` @ 12 MHz) |
| Slot 1 | `0x80C0–0x80FF` | `0x73` / `0xF3` | RS-232 Serial Module (INS8250, wired to `INT0`) |
| Slot 2 | `0x8100–0x813F` | `0xEF` | SASI Hard Disk Adapter + Xebec S1410 (`C:`) |
| Slot 4 | `0x8180–0x81BF` | `0x9D` | CompactFlash Module (XT-CF registers; not a historical module) |

## See Also

- [ROMs, MiSTer OSD & Hard Disk Setup](ROM_AND_STORAGE.md)
- [Verilator Simulator, SDL2 GUI & Verification](SIMULATOR.md)
