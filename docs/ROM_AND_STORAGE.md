# ROMs, MiSTer OSD & Storage Setup

[← Back to README](../Readme.md)

## ROM Setup (`boot.rom`)

[`mindset_top.sv`](../rtl/mindset_top.sv) automatically detects the BIOS size when `/media/fat/games/Mindset/boot.rom` (`ioctl_index = 0`) is loaded: **38 KB** selects the 32 KB M1001 BIOS (`0xF8000–0xFFFFF`), while **70 KB** selects the 64 KB Mindset II (`M1500`) BIOS (`0xF0000–0xFFFFF`).

### M1001 (1984) — 38 KB `boot.rom` (BIOS v1.7)

| Offset | Size | ROM | MAME Filename | CRC32 |
| --- | --- | --- | --- | --- |
| `0x0000–0x7FFF` | 32 KB | Main BIOS (interleaved) | `1.7_lo.u60` (even) + `1.7_hi.u59` (odd) | `00474dc1` / `1434af10` |
| `0x8000–0x87FF` | 2 KB | System `i8042` MCU | `253002-001.u17` | `69da82c9` |
| `0x8800–0x8FFF` | 2 KB | Sound `i8042` MCU | `253006-001.u16` | `7bea5edd` |
| `0x9000–0x97FF` | 2 KB | Keyboard `i8749` MCU | `kbd_v3.0.bin` | `1c6aa433` |

Quick Python snippet to create 38 KB M1001 `boot.rom`:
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

### Mindset II (1986, M1500) — 70 KB `boot.rom` (BIOS v2.10)

| Offset | Size | ROM | Filename | Notes |
| --- | --- | --- | --- | --- |
| `0x00000–0x0FFFF` | 64 KB | Main BIOS (interleaved) | `mindset2bios210lo.bin` (even) + `mindset2bios210hi.bin` (odd) | `V2.10` (`0xF0000–0xFFFFF`), includes built-in SASI Fixed Disk BIOS |
| `0x10000–0x107FF` | 2 KB | System `i8042` MCU | `253002-001.u17` | Shared with M1001 |
| `0x10800–0x10FFF` | 2 KB | Sound `i8042` MCU | `253006-001.u16` | Shared with M1001 |
| `0x11000–0x117FF` | 2 KB | Keyboard `i8749` MCU | `kbd_v3.0.bin` | Shared with M1001 |

Quick Python snippet to create 70 KB Mindset II `boot.rom`:
```bash
python3 -c '
lo = open("mindset2bios210lo.bin", "rb").read()
hi = open("mindset2bios210hi.bin", "rb").read()
bios = bytes(b for pair in zip(lo, hi) for b in pair)
out = bios + open("253002-001.u17", "rb").read() + open("253006-001.u16", "rb").read() + open("kbd_v3.0.bin", "rb").read()
assert len(out) == 0x11800
open("boot.rom", "wb").write(out)
'
```

## MiSTer OSD Options

- **Mount Floppy A: / B:** (`IMG` / `DSK` floppy disk images)
- **Mount Hard Disk C:** (`HDV` / `IMG` raw 10 MB / 20 MB HH-725 / 57 MB SASI hard disk images)
- **Mount NVRAM Image:** (`SAV` / `NVR` on `VD3`: 512 B or 32 B for System MCU 32-byte NVRAM; 4,608 B adds Cart 1 4 KB hybrid NVRAM; 8,704 B adds Cart 1 + Cart 2 4 KB hybrid NVRAM; auto-loads on mount)
- **Mount CompactFlash Card:** (`IMG` / `HDV` / `VHD` raw card image on `VD4`, for the XTIDE Universal BIOS cartridge)
- **Save NVRAM:** (appears when an NVRAM image is mounted on `VD3`) writes current NVRAM back to SD
- **Load Cart 1 (Left) / Cart 2 (Right):** (`ROM` / `BIN` front cartridge images up to 128 KB, e.g. Mindset Hard Disk BIOS v1.02 or Video Titler v1.06)
- **Hardware** *(optional expansion modules default to Disabled; System NVRAM defaults to Battery / Auto-Boot)*:
  - Machine Profile (`Auto (by BIOS)` / `M1001 (256K/32K)` / `Mindset II (512K/128K)` / `512K RAM / 32K VRAM`) — auto-selects 512 KB RAM / 128 KB VRAM for 64 KB BIOSes or 256 KB / 32 KB for 32 KB BIOSes unless overridden
  - Mouse Port (`Port B (Default)` / `Port A`) — swaps Mouse & Joystick between controller ports (needed by `MOUSE.EXE` on `mindset360.imd`, which reads Port A)
  - Stereo Sound Module (`Disabled` / `Enabled`)
  - RS-232 Serial Module (`Disabled` / `Enabled`)
  - SASI Hard Disk (`Disabled` / `Enabled`)
  - CompactFlash (XTIDE) (`Disabled` / `Enabled`)
  - Cart 1 NVRAM (`Disabled` / `Enabled`)
  - Cart 2 NVRAM (`Disabled` / `Enabled`)
  - System NVRAM (`Battery (Auto-Boot)` / `Power Fail`) — syncs live MiSTer `hps_io` RTC and skips the red `Power Fail` halt on cold boot
  - NVRAM Autosave (`Off` / `On`) — debounces (~2 s) and automatically writes changes to System Config bytes (`0x09–0x1F`) or Cart 1/2 hybrid NVRAM to the mounted `VD3` image (ignores ticking RTC bytes `0x00–0x08`)
- **Audio & Video**: Aspect ratio (`Original 4:3`, `Full Screen`, `Custom`), Integer Scaling (`video_freak`), Scanlines (`None`/`25%`/`50%`/`75%`), Stereo Mix (`None`/`25%`/`50%`/`100%`), On-Board Beeper (`Enabled`/`Muted`), Gamma Correction (`video_mixer`)

## Hard Disk Images (`C:`)

The Slot 2 SASI Hard Disk module auto-detects the Mindset Hard Disk BIOS v1.02 drive geometry from the raw `.hdv` / `.img` file size:

| Drive Type | Geometry (C × H × S × 512 B) | Exact Size (Bytes) | Auto-Detect Range | Notes |
| --- | --- | ---: | --- | --- |
| **Type 0** (ST-412 10 MB) | `306 × 4 × 17 × 512` | `10,653,696` | `≤ 12 MB` | Classic 10 MB MFM drive |
| **Type 2** (Microscience HH-725 20 MB) | `612 × 4 × 17 × 512` | `21,307,392` | `12 MB – 30 MB` | Recommended Mindset 20 MB drive |
| **Type 3** (57 MB) | `841 × 8 × 17 × 512` | `58,560,512` | `> 30 MB` | Large SASI drive (DOS 2.x/3.x partition max is 16–32 MB) |

### Creating a Blank 20 MB HH-725 Image

```bash
# Linux / macOS
truncate -s 21307392 hh725_20mb.hdv
# (or: dd if=/dev/zero of=hh725_20mb.hdv bs=512 count=41616)

# Windows (PowerShell / cmd)
fsutil file createnew hh725_20mb.hdv 21307392

# Any OS with Python 3
python3 -c 'open("hh725_20mb.hdv", "wb").truncate(612 * 4 * 17 * 512)'
```

### Initializing & Formatting `C:`

1. Boot with the **Mindset Hard Disk BIOS v1.02** cartridge in Cart 1 (`--cart1-lo Mindset-HardDisk-Cart-LO-U3-27C64-A900.bin --cart1-hi Mindset-HardDisk-Cart-HI-U1-27C64-0375.bin`), `--hd hh725_20mb.hdv`, and an MS-DOS boot floppy (`--floppy-a dos.imd`).
2. Keep **`1. Cart 1`** first in Mindset System Configuration `Program Load Priority` (the default) so `Hard Disk BIOS Installed. Version 1.02` initializes `INT 13h` before booting MS-DOS.
3. Allow ~24 s Mindset-time on cold spin-up (~6 s on warm `Ctrl+Alt+Del`) for the SASI target/LUN scan to print `Fixed disk 0 has 1 drives.`.
4. Partition with `FDISK` (for standalone MS-DOS 2.11Z boot, keep the primary active DOS partition at **≤ 480 cylinders / ~16 MB** so it uses 4 KB clusters — see below), reboot, and format with **`HFORMAT C: /S`** (and copy any DOS utilities such as `COMMAND.COM` / `AUTOEXEC.BAT` onto `C:`).
   > **Note (`Divide overflow` with `FORMAT.COM`):** Standard Mindset `FORMAT.COM` contains a 1984 signed 16-bit divide bug (`CWD; DIV 17`) that overflows past 16 MB (LBA 32,768). Always use Mindset's **`HFORMAT.COM`** for 20 MB HH-725 drives (or use a 10 MB Type 0 image if using `FORMAT.COM`).

### Booting Directly from Hard Disk (`C:`)

Once `C:` is partitioned (with an active DOS partition) and formatted with system files (`HFORMAT C: /S`), you can cold-boot straight from `C:` with **no floppy in `A:`**:

- **In `Vmindset_top` (Simulator)**:
  Omit `--floppy-a` (or eject Floppy `A:` in the Dear ImGui **Drives & Media** window and click **Machine → Hard Reset**):
  ```bash
  ./sim/build/Vmindset_top --gui \
    --bios boot.rom \
    --cart1-lo Mindset-HardDisk-Cart-LO-U3-27C64-A900.bin \
    --cart1-hi Mindset-HardDisk-Cart-HI-U1-27C64-0375.bin \
    --hd hh725_20mb.hdv
  ```
  *(Passing `--hd` automatically enables the Slot 2 SASI Hard Disk module.)*
- **On MiSTer FPGA**:
  1. In the OSD, open **Hardware → SASI Hard Disk** and set it to **`Enabled`**.
  2. **Load Cart 1 (Left)** with an interleaved 16 KB Hard Disk BIOS v1.02 `.rom`/`.bin` image.
  3. **Mount Hard Disk C:** with your formatted `.hdv`/`.img` file, and leave **Floppy A:** unmounted.
  4. Reset the core (`Reset` in OSD).
- **What happens at boot**:
  1. Keep **`1. Cart 1`** first in Mindset System Configuration `Program Load Priority` (the default) so BIOS v1.7 launches the Hard Disk Cartridge.
  2. The cartridge prints `Hard Disk BIOS Installed. Version 1.02` and scans SASI Target 0 (~24 s Mindset-time on cold boot, ~6 s on warm reset), printing `Fixed disk 0 has 1 drive.`.
  3. Because Floppy `A:` is empty, the cartridge falls back directly to `C:` (`DL=0x80`), loads the MBR (LBA 0) → active partition VBR → `IO.SYS` + `MSDOS.SYS` + `COMMAND.COM`, and boots straight to the `C>` prompt.
  > **Tip:** If you leave a bootable floppy in `A:`, the Hard Disk Cartridge always checks Floppy `A:` first and only boots `C:` when `A:` is empty or non-bootable.

### Hard Disk Cartridge Versions (`v1.02` vs. `X217` / `Version x1.27`)

Two Mindset Hard Disk Cart 1 ROM sets exist (interleaved from `LO` even / `HI` odd 8 KB EPROMs into `0x80000`):

- **`v1.02`** (`Mindset-HardDisk-Cart-LO-U3-27C64-A900.bin` + `HI-U1-27C64-0375.bin`, recommended for M1001 BIOS v1.7):
  - Prints `Hard Disk BIOS Installed. Version 1.02`.
  - Patched derivative of `X217` that removes the obsolete `x1.27` interrupt vector overrides, removes the `"Press any key to continue..."` boot pause, and sets Type 2 (`0x5F`) to **`612×4×17`** (20 MB HH-725) and Type 3 (`0x4F`) to **`841×8×17`** (57 MB).
- **`X217` (`Version x1.27`)** (`Mind_Hard_LO_X217.bin` + `Mind_Hard_HI_X217.bin`):
  - Mindset's 1984 Hard Disk + BIOS Patch Cartridge (`(c) MINDSET Corp. 1984   Version x1.27`), originally intended for pre-v1.7 system BIOSes.
  - Installs its own `INT 10h`/`EEh`/`EFh`/IRQ patches, pauses with `"Press any key to continue..."`, and defines 306-cylinder geometries (`306×4×17` Type 0/1 = 10 MB, `306×8×17` Type 2 = 20 MB 8-head, `306×12×17` Type 3 = 30 MB 12-head).
  - Both `v1.02` and `X217` boot standalone from `C:` on `Mindset_MiSTer`, but disk images partitioned under `v1.02` Type 2 (`612×4×17`) are not CHS-interchangeable with `X217` Type 2 (`306×8×17`).
- **Mindset II Built-in Fixed Disk BIOS (`V2.10`)**:
  - Mindset II BIOS v2.10 integrates SASI Fixed Disk initialization (`INT 13h`/`INT 19h`) directly into the 64 KB system ROM, so **`C:` cold-boots standalone with SASI enabled and no Cart 1 inserted**.
  - Its built-in `INT 41h` geometry table uses the 306-cylinder layout (`306×4×17` 10 MB Type 0/1, `306×8×17` 20 MB Type 2, `306×12×17` 30 MB Type 3 — matching `X217`); inserting Cart 1 **`v1.02`** overrides `INT 13h` to use `612×4×17` / `841×8×17`.

### `1410SAME.EXE` (`"Disk INT-13 Trap For Xebec Firmware Prom Installed"`) & Standalone `C:` Boot

- **`1410SAME.EXE` compatibility**: On real 1984 hardware, Mindset's Hard Disk BIOS `INT 13h AH=09` sent `0x0B` eight times instead of the 8-byte geometry table, causing Xebec S1410A controllers running the 306-cylinder `MINDHD_X104683D.bin` PROM to revert to 306 cylinders after resets (`AH=00`/`0D`/`11`). `1410SAME.EXE` (from `dos.imd`) trapped `INT 13h` to re-issue SASI Initialize Drive Characteristics (`0x0C` + 613-cylinder parameters).
  - On `Mindset_MiSTer`, [`mindset_sasi_hd.sv`](../rtl/mindset_sasi_hd.sv) uses direct 21-bit LBA addressing and keeps the mounted image capacity across resets, so **`1410SAME.EXE` is not required** to boot `C:`—and it is **100% compatible** if invoked from `AUTOEXEC.BAT`.
- **MS-DOS 2.11Z standalone `C:` boot partition size (<= 16 MB / 4 KB clusters)**:
  - `HFORMAT`'s VBR loads `IO.SYS` + `MSDOS.SYS` sequentially starting at `0060:0000` (`0x0600`) in whole clusters. Keeping the bootable MS-DOS 2.11Z FAT12 partition at **<= 480 cylinders (~16 MB, 8 sectors/cluster = 4 KB clusters)** keeps `IO.SYS` + `MSDOS.SYS` within `0x0600–0x75FF` (below the VBR at `0x7C00`) so the system cold-boots reliably directly from `C:` with no floppy in `A:`. A >16 MB FAT12 partition forces 8 KB clusters, pushing `MSDOS.SYS` up to `0x85FF` and overwriting the running VBR at `0x7C00` during boot.

## CompactFlash Card (XTIDE Universal BIOS)

Slot 4 can hold a CompactFlash module. No real Mindset had one: it is there for the Mindset version of
[XTIDE Universal BIOS](https://github.com/thePublicer/XTIDE_Mindset), which is a cartridge (`xub_mindset.bin`,
16 KB) and works on both the M1001 and the Mindset II.

- **Simulator**: `./sim/build/Vmindset_top --gui --bios boot.rom --cart1 xub_mindset.bin --cf card.img`
- **MiSTer FPGA**: set **Hardware → CompactFlash (XTIDE)** to **`Enabled`**, load `xub_mindset.bin` as Cart 1,
  mount the image with **Mount CompactFlash Card** and reset the core.

The card image is raw, of any size up to 128 GB. `FDISK` and `HFORMAT` know only the SASI disk and can't
prepare it. Use `mindsetcf.pl` from XTIDE_Mindset: `perl Tools/mindsetcf.pl --blank card.img` makes a blank,
formatted image, to which `SYS C:` and `COPY COMMAND.COM C:` from your MS-DOS floppy add DOS (press **A** while
the cartridge looks for drives to start from the floppy). `perl Tools/mindsetcf.pl disk.hdv card.img` converts
an image of a SASI disk, which does not boot from the card as it is: the card reports 16 heads and 63 sectors.
Mounting a card while the machine runs is like swapping a real one: reset afterwards.

## Battery-Backed System NVRAM & RTC

The System `i8042` MCU stores 32 bytes of battery-backed configuration & clock state in internal `RAM[0x20–0x3F]`:
- **`0x3D` (cmd `0x9D`)**: System Configuration (`0x34` default: bit 5 = valid / no `Power Fail`, TV display, Beeper off, `1. Cart 1 / 2. Cart 2 / 3. Disk`)
- **`0x3E` (cmd `0x9E`)**: Screen Position (`0x6D` default: centered)
- **`0x22–0x28` (cmds `0x82–0x88`)**: Binary Seconds, Minutes, Hours, Day of Week (`1–7`), Day, Month, Year — automatically synced from MiSTer `hps_io` RTC or the simulator host clock.

In `Vmindset_top`, pass `--nvram mindset.nvram` to load and persist this 32-byte file across sessions (also loadable via `ioctl_index = 6`).

## See Also

- [Hardware Architecture](ARCHITECTURE.md)
- [Verilator Simulator, SDL2 GUI & Verification](SIMULATOR.md)
