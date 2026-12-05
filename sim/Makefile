# Mindset MiSTer FPGA Core - Simulation & Verification Makefile
ROOT_DIR   := $(abspath ..)
RTL_DIR    := $(ROOT_DIR)/rtl
S80X86_DIR := $(RTL_DIR)/s80x86
BUILD_DIR  := $(CURDIR)/build
VERILATOR  ?= verilator

S80X86_SRCS := \
	$(S80X86_DIR)/config.v \
	$(S80X86_DIR)/MicrocodeTypes.sv \
	$(S80X86_DIR)/RegisterEnum.sv \
	$(S80X86_DIR)/FlagsEnum.sv \
	$(S80X86_DIR)/Instruction.sv \
	$(S80X86_DIR)/InstructionDefinitions.sv \
	$(S80X86_DIR)/alu/aaa.sv \
	$(S80X86_DIR)/alu/aas.sv \
	$(S80X86_DIR)/alu/adc.sv \
	$(S80X86_DIR)/alu/add.sv \
	$(S80X86_DIR)/alu/and.sv \
	$(S80X86_DIR)/alu/bound.sv \
	$(S80X86_DIR)/alu/daa.sv \
	$(S80X86_DIR)/alu/das.sv \
	$(S80X86_DIR)/alu/enter.sv \
	$(S80X86_DIR)/alu/extend.sv \
	$(S80X86_DIR)/alu/flags.sv \
	$(S80X86_DIR)/alu/mul.sv \
	$(S80X86_DIR)/alu/not.sv \
	$(S80X86_DIR)/alu/or.sv \
	$(S80X86_DIR)/alu/rcl.sv \
	$(S80X86_DIR)/alu/rcr.sv \
	$(S80X86_DIR)/alu/rol.sv \
	$(S80X86_DIR)/alu/ror.sv \
	$(S80X86_DIR)/alu/sar.sv \
	$(S80X86_DIR)/alu/shift_flags.sv \
	$(S80X86_DIR)/alu/shl.sv \
	$(S80X86_DIR)/alu/shr.sv \
	$(S80X86_DIR)/alu/sub.sv \
	$(S80X86_DIR)/alu/xor.sv \
	$(S80X86_DIR)/alu/ALU.sv \
	$(S80X86_DIR)/InsnDecoder.sv \
	$(S80X86_DIR)/Microcode.sv \
	$(S80X86_DIR)/CSIPSync.sv \
	$(S80X86_DIR)/Divider.sv \
	$(S80X86_DIR)/Fifo.sv \
	$(S80X86_DIR)/Flags.sv \
	$(S80X86_DIR)/ImmediateReader.sv \
	$(S80X86_DIR)/IP.sv \
	$(S80X86_DIR)/JumpTest.sv \
	$(S80X86_DIR)/LoadStore.sv \
	$(S80X86_DIR)/LoopCounter.sv \
	$(S80X86_DIR)/ModRMDecode.sv \
	$(S80X86_DIR)/PosedgeToPulse.sv \
	$(S80X86_DIR)/Prefetch.sv \
	$(S80X86_DIR)/RegisterFile.sv \
	$(S80X86_DIR)/SegmentOverride.sv \
	$(S80X86_DIR)/SegmentRegisterFile.sv \
	$(S80X86_DIR)/TempReg.sv \
	$(S80X86_DIR)/MemArbiter.sv \
	$(S80X86_DIR)/Core.sv

CORE_SRCS := \
	$(S80X86_SRCS) \
	$(RTL_DIR)/mindset_clocks.sv \
	$(RTL_DIR)/i80186_pcb.sv \
	$(RTL_DIR)/mindset_vdp.sv \
	$(RTL_DIR)/mindset_gcp.sv \
	$(RTL_DIR)/mcs48_upi41.sv \
	$(RTL_DIR)/mindset_kbd.sv \
	$(RTL_DIR)/mindset_sound.sv \
	$(RTL_DIR)/mindset_iotrap.sv \
	$(RTL_DIR)/i8272_fdc.sv \
	$(RTL_DIR)/mindset_rs232.sv \
	$(RTL_DIR)/mindset_top.sv

VFLAGS := \
	-Wall \
	-Wno-GENUNNAMED \
	-DMICROCODE_ROM_PATH=\"$(S80X86_DIR)\" \
	-I$(S80X86_DIR) \
	-I$(S80X86_DIR)/alu \
	-I$(RTL_DIR)

.PHONY: all lint sim test test-clocks test-pcb test-vdp test-gcp test-mcu test-fdc test-rs232 test-cpu test-frame clean

all: lint sim

lint:
	$(VERILATOR) --lint-only $(VFLAGS) --top-module mindset_top $(CORE_SRCS)

$(BUILD_DIR)/Vmindset_top: $(CORE_SRCS) $(CURDIR)/sim_main.cpp
	@mkdir -p $(BUILD_DIR)
	$(VERILATOR) --cc --exe --build --trace -j 0 \
		--Mdir $(BUILD_DIR) \
		--top-module mindset_top \
		$(VFLAGS) \
		-CFLAGS "-O2 $(shell pkg-config --cflags libpng)" \
		-LDFLAGS "$(shell pkg-config --libs libpng)" \
		$(CORE_SRCS) $(CURDIR)/sim_main.cpp

sim: $(BUILD_DIR)/Vmindset_top

test-clocks:
	$(MAKE) -f $(CURDIR)/tests/Makefile.clocks
	@! grep -q "<failure" $(CURDIR)/tests/results_clocks.xml

test-pcb:
	$(MAKE) -f $(CURDIR)/tests/Makefile.pcb
	@! grep -q "<failure" $(CURDIR)/tests/results_pcb.xml

test-vdp:
	$(MAKE) -f $(CURDIR)/tests/Makefile.vdp
	@! grep -q "<failure" $(CURDIR)/tests/results_vdp.xml

test-gcp:
	$(MAKE) -f $(CURDIR)/tests/Makefile.gcp
	@! grep -q "<failure" $(CURDIR)/tests/results_gcp.xml

test-mcu:
	$(MAKE) -f $(CURDIR)/tests/Makefile.mcu
	@! grep -q "<failure" $(CURDIR)/tests/results_mcu.xml
	$(MAKE) -f $(CURDIR)/tests/Makefile.sound
	@! grep -q "<failure" $(CURDIR)/tests/results_sound.xml
	$(MAKE) -f $(CURDIR)/tests/Makefile.kbd
	@! grep -q "<failure" $(CURDIR)/tests/results_kbd.xml

test-fdc:
	$(MAKE) -f $(CURDIR)/tests/Makefile.fdc
	@! grep -q "<failure" $(CURDIR)/tests/results_fdc.xml

test-rs232:
	$(MAKE) -f $(CURDIR)/tests/Makefile.rs232
	@! grep -q "<failure" $(CURDIR)/tests/results_rs232.xml

test-cpu:
	$(MAKE) -f $(CURDIR)/tests/Makefile.cpu
	@! grep -q "<failure" $(CURDIR)/tests/results_cpu.xml

test-frame: sim
	pytest -q $(CURDIR)/tests/test_top_frame.py

test: lint test-clocks test-pcb test-vdp test-gcp test-mcu test-fdc test-rs232 test-cpu test-frame

clean:
	rm -rf $(BUILD_DIR) $(CURDIR)/sim_build $(CURDIR)/results.xml $(CURDIR)/*.vcd $(CURDIR)/*.png
	rm -rf $(CURDIR)/tests/sim_build* $(CURDIR)/tests/results*.xml $(CURDIR)/tests/__pycache__
