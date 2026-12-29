# Vendored s80x86 CPU Core

- **Upstream**: https://github.com/jamieiles/80x86 (commit `a12778b`)
- **License**: GNU General Public License v3.0 (see `COPYING`)
- **Build configuration**:
  - `S80X86_PSEUDO_286 = 0` (native 80186 flags `FLAGS[15:12] = 4'b1111`)
  - `S80X86_TRAP_ESCAPE = 0` (default 80186 reset state)
- **Generated artifacts included**:
  - `config.v`
  - `InstructionDefinitions.sv`
  - `MicrocodeTypes.sv`
  - `Microcode.sv`
  - `microcode.bin` (used by Verilator simulation via `-DMICROCODE_ROM_PATH`)
  - `microcode.mif` (used by Quartus synthesis via `ram_init_file`)
- **Local patches**:
  - `Core.sv` and `Microcode.sv`: input `trap_escape` (`RELREG` bit 15) raises `INT 7` for `ESC` opcodes `D8`-`DF` at run time, through the bad opcode microcode. `S80X86_TRAP_ESCAPE` stays 0, so the microcode files are unchanged.
  - `Core.sv`: instruction pacing. `cpu_insn_start`, `cpu_branch_flush` and `cpu_pace_extra` tell `mindset_top.sv` how many 80186 clocks to charge; `pace_hold` holds the next instruction and `pace_rep_hold` the next memory access of a `REP` string instruction.
  - `alu/daa.sv` and `alu/das.sv`: separated `reg [15:0] tmp;` declaration from assignment inside `do_daa`/`do_das` for IEEE 1800 SystemVerilog compliance and Verilator 5.x compatibility.
