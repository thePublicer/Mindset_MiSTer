# Mindset MiSTer FPGA Core - Simulation & Verification Makefile
# Cross-platform: Linux, macOS (Homebrew), Windows (MSYS2 UCRT64 / WSL2)

UNAME_S := $(shell uname -s 2>/dev/null || echo Unknown)
ifneq (,$(findstring MINGW,$(UNAME_S))$(findstring MSYS,$(UNAME_S))$(findstring CYGWIN,$(UNAME_S)))
  IS_WINDOWS := 1
  EXEEXT     := .exe
  S80X86_ROM_DIR := $(shell cygpath -m "$(abspath ../rtl/s80x86)")
else
  IS_WINDOWS := 0
  EXEEXT     :=
  S80X86_ROM_DIR := $(abspath ../rtl/s80x86)
endif

# Relative paths avoid Windows drive-letter colons in Make rules on MSYS2.
ROOT_DIR   := ..
RTL_DIR    := $(ROOT_DIR)/rtl
S80X86_DIR := $(RTL_DIR)/s80x86
BUILD_DIR  := build
VERILATOR  ?= verilator
PYTHON     ?= $(shell command -v python3 2>/dev/null || command -v python 2>/dev/null || echo python3)
USE_LIBPNG ?= auto
USE_SDL2   ?= auto
USE_IMGUI  ?= auto
TRACE      ?= 1

# Auto-detect libpng via pkg-config; fall back to built-in zero-dependency PNG writer
ifeq ($(USE_LIBPNG),auto)
  HAVE_LIBPNG := $(shell pkg-config --exists libpng 2>/dev/null && echo 1 || echo 0)
else
  HAVE_LIBPNG := $(USE_LIBPNG)
endif

ifeq ($(HAVE_LIBPNG),1)
  PNG_CFLAGS  := -DUSE_LIBPNG $(shell pkg-config --cflags libpng)
  PNG_LDFLAGS := $(shell pkg-config --libs libpng)
else
  PNG_CFLAGS  :=
  PNG_LDFLAGS :=
endif

# Auto-detect SDL2 via pkg-config for real-time video, audio, and input (--gui)
ifeq ($(USE_SDL2),auto)
  HAVE_SDL2 := $(shell pkg-config --exists sdl2 2>/dev/null && echo 1 || echo 0)
else
  HAVE_SDL2 := $(USE_SDL2)
endif

ifeq ($(HAVE_SDL2),1)
  SDL2_CFLAGS  := -DUSE_SDL2 -DSDL_MAIN_HANDLED $(shell pkg-config --cflags sdl2)
  SDL2_LDFLAGS := $(shell pkg-config --libs sdl2)
else
  SDL2_CFLAGS  :=
  SDL2_LDFLAGS :=
endif

# Auto-enable vendored Dear ImGui overlay when SDL2 is enabled
ifeq ($(USE_IMGUI),auto)
  ifeq ($(HAVE_SDL2),1)
    HAVE_IMGUI := $(if $(wildcard third_party/imgui/imgui.h),1,0)
  else
    HAVE_IMGUI := 0
  endif
else
  HAVE_IMGUI := $(if $(filter 1,$(HAVE_SDL2)),$(USE_IMGUI),0)
endif

ifeq ($(HAVE_IMGUI),1)
  IMGUI_DIR    := third_party/imgui
  IMGUI_CFLAGS := -DUSE_IMGUI -I../$(IMGUI_DIR) -I../$(IMGUI_DIR)/backends
  IMGUI_SRCS   := \
	$(IMGUI_DIR)/imgui.cpp \
	$(IMGUI_DIR)/imgui_draw.cpp \
	$(IMGUI_DIR)/imgui_tables.cpp \
	$(IMGUI_DIR)/imgui_widgets.cpp \
	$(IMGUI_DIR)/backends/imgui_impl_sdl2.cpp \
	$(IMGUI_DIR)/backends/imgui_impl_sdlrenderer2.cpp
else
  IMGUI_CFLAGS :=
  IMGUI_SRCS   :=
endif

ifeq ($(TRACE),1)
  TRACE_VFLAGS := --trace
  TRACE_CFLAGS := -DUSE_TRACE
else
  TRACE_VFLAGS :=
  TRACE_CFLAGS :=
endif

ifeq ($(IS_WINDOWS),1)
  # Work around GCC 16 MinGW-w64 PR 125359 (undefined std::string&& ctor under C++20 default)
  WIN_CFLAGS  := -std=c++17
  WIN_LDFLAGS := -lws2_32
else
  WIN_CFLAGS  :=
  WIN_LDFLAGS :=
endif

SIM_CFLAGS  := -O3 $(TRACE_CFLAGS) $(PNG_CFLAGS) $(SDL2_CFLAGS) $(IMGUI_CFLAGS) $(WIN_CFLAGS)
SIM_LDFLAGS := $(strip $(PNG_LDFLAGS) $(SDL2_LDFLAGS) $(WIN_LDFLAGS))

SIM_BIN := $(BUILD_DIR)/Vmindset_top$(EXEEXT)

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
	$(RTL_DIR)/mindset_sasi_hd.sv \
	$(RTL_DIR)/mindset_cf.sv \
	$(RTL_DIR)/mindset_top.sv

VFLAGS := \
	-Wall \
	-Wno-GENUNNAMED \
	-DMICROCODE_ROM_PATH=\"$(S80X86_ROM_DIR)\" \
	-I$(S80X86_DIR) \
	-I$(S80X86_DIR)/alu \
	-I$(RTL_DIR)

# Portable JUnit XML check (works identically on Linux, macOS, and Windows)
define check_xml
	@$(PYTHON) -c "import sys, xml.etree.ElementTree as ET; root = ET.parse(sys.argv[1]).getroot(); fails = root.findall('.//failure') + root.findall('.//error'); sys.exit(1 if fails else 0)" $(1)
endef

.PHONY: all lint sim test test-native test-clocks test-pcb test-vdp test-gcp test-mcu test-fdc test-rs232 test-sasi test-cf test-ddram test-nvram test-cpu test-frame clean

all: lint sim

lint:
	$(VERILATOR) --lint-only -Wall -Wno-GENUNNAMED -I$(RTL_DIR) $(RTL_DIR)/mindset_ddram.sv
	$(VERILATOR) --lint-only -Wall -Wno-GENUNNAMED -I$(RTL_DIR) $(RTL_DIR)/mindset_nvram_sd.sv
	$(VERILATOR) --lint-only $(VFLAGS) --top-module mindset_top $(CORE_SRCS)
	$(VERILATOR) --lint-only $(VFLAGS) -GUSE_EXT_RAM="1'b1" --top-module mindset_top $(CORE_SRCS)

$(SIM_BIN): $(CORE_SRCS) sim_main.cpp sdl_frontend.hpp imgui_overlay.hpp ntsc_composite.hpp rs232_bridge.hpp video_recorder.hpp $(IMGUI_SRCS)
	@mkdir -p $(BUILD_DIR)
	$(VERILATOR) --cc --exe --build $(TRACE_VFLAGS) -j 0 \
		--Mdir $(BUILD_DIR) \
		--top-module mindset_top \
		$(VFLAGS) \
		-CFLAGS "$(SIM_CFLAGS)" \
		$(if $(SIM_LDFLAGS),-LDFLAGS "$(SIM_LDFLAGS)") \
		$(CORE_SRCS) sim_main.cpp $(IMGUI_SRCS)

sim: $(SIM_BIN)

test-clocks:
	$(MAKE) -f tests/Makefile.clocks PYTHON="$(PYTHON)"
	$(call check_xml,tests/results_clocks.xml)

test-pcb:
	$(MAKE) -f tests/Makefile.pcb PYTHON="$(PYTHON)"
	$(call check_xml,tests/results_pcb.xml)

test-vdp:
	$(MAKE) -f tests/Makefile.vdp PYTHON="$(PYTHON)"
	$(call check_xml,tests/results_vdp.xml)

test-gcp:
	$(MAKE) -f tests/Makefile.gcp PYTHON="$(PYTHON)"
	$(call check_xml,tests/results_gcp.xml)

test-mcu:
	$(MAKE) -f tests/Makefile.mcu PYTHON="$(PYTHON)"
	$(call check_xml,tests/results_mcu.xml)
	$(MAKE) -f tests/Makefile.sound PYTHON="$(PYTHON)"
	$(call check_xml,tests/results_sound.xml)
	$(MAKE) -f tests/Makefile.kbd PYTHON="$(PYTHON)"
	$(call check_xml,tests/results_kbd.xml)

test-fdc:
	$(MAKE) -f tests/Makefile.fdc PYTHON="$(PYTHON)"
	$(call check_xml,tests/results_fdc.xml)

test-rs232:
	$(MAKE) -f tests/Makefile.rs232 PYTHON="$(PYTHON)"
	$(call check_xml,tests/results_rs232.xml)

test-sasi:
	$(MAKE) -f tests/Makefile.sasi PYTHON="$(PYTHON)"
	$(call check_xml,tests/results_sasi.xml)

test-cf:
	$(MAKE) -f tests/Makefile.cf PYTHON="$(PYTHON)"
	$(call check_xml,tests/results_cf.xml)

test-ddram:
	$(MAKE) -f tests/Makefile.ddram PYTHON="$(PYTHON)"
	$(call check_xml,tests/results_ddram.xml)

test-nvram:
	$(MAKE) -f tests/Makefile.nvram PYTHON="$(PYTHON)"
	$(call check_xml,tests/results_nvram.xml)

test-cpu:
	$(MAKE) -f tests/Makefile.cpu PYTHON="$(PYTHON)"
	$(call check_xml,tests/results_cpu.xml)

test-frame: sim
	$(PYTHON) -m pytest -q tests/test_top_frame.py

test-native: lint test-frame

ifeq ($(IS_WINDOWS),1)
test: lint test-frame
	@echo "Note: Native Windows MSYS2 ran Verilator lint, Vmindset_top.exe build, and pytest frame/blitter tests."
	@echo "      For cocotb VPI unit tests on Windows (upstream cocotb builds libcocotbvpi_verilator on POSIX only), use WSL2."
else
test: lint test-clocks test-pcb test-vdp test-gcp test-mcu test-fdc test-rs232 test-sasi test-cf test-ddram test-nvram test-cpu test-frame
endif

clean:
	rm -rf $(BUILD_DIR) sim_build results.xml *.vcd *.png
	rm -rf tests/sim_build* tests/results*.xml tests/__pycache__
