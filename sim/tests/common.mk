# Common cross-platform settings for Mindset cocotb/Verilator testbenches
# Supports Linux, macOS (Homebrew Intel & Apple Silicon), and Windows (MSYS2 UCRT64/MINGW64)
# Compatible with both cocotb 1.9.x (Verilator 5.020+) and cocotb 2.x (Verilator 5.036+).

SIM ?= verilator
TOPLEVEL_LANG := verilog
PYTHON ?= $(shell command -v python3 2>/dev/null || command -v python 2>/dev/null || echo python3)

UNAME_S := $(shell uname -s 2>/dev/null || echo Unknown)
ifneq (,$(findstring MINGW,$(UNAME_S))$(findstring MSYS,$(UNAME_S))$(findstring CYGWIN,$(UNAME_S)))
  IS_WINDOWS := 1
  PATHSEP := ;
  TESTS_DIR_PY := $(shell cygpath -m "$(CURDIR)/tests")
  S80X86_ROM_DIR := $(shell cygpath -m "$(abspath ../rtl/s80x86)")
else
  IS_WINDOWS := 0
  PATHSEP := :
  TESTS_DIR_PY := $(CURDIR)/tests
  S80X86_ROM_DIR := $(abspath ../rtl/s80x86)
endif

# Use relative paths for RTL/build directories so GNU Make on MSYS2 never
# encounters Windows drive-letter colons (C:/) in target or prerequisite names.
ROOT_DIR   := ..
RTL_DIR    := $(ROOT_DIR)/rtl
S80X86_DIR := $(RTL_DIR)/s80x86

export PYTHONPATH := $(TESTS_DIR_PY)$(if $(PYTHONPATH),$(PATHSEP)$(PYTHONPATH))

# cocotb 2.x uses COCOTB_TEST_MODULES; cocotb 1.9.x uses MODULE (lazy = expands after MODULE is set)
COCOTB_TEST_MODULES = $(MODULE)

COCOTB_MAKEFILES := $(shell $(PYTHON) -c "import importlib.util as u, importlib as i; m = i.import_module('cocotb_tools.config' if u.find_spec('cocotb_tools') else 'cocotb.config'); print(m.makefiles_dir)")
ifeq ($(IS_WINDOWS),1)
  COCOTB_MAKEFILES := $(shell cygpath -u "$(COCOTB_MAKEFILES)")
endif
