//============================================================================
//  1984 Mindset Personal Computer - MiSTer FPGA Core
//  Phase 6 Top-Level Architecture:
//    - Single 28.636363 MHz clock domain + exact subsystem clock enables
//    - s80x86 Intel 80186-ISA CPU core + MemArbiter
//    - Intel 80186 Integrated Peripheral Control Block (PIC, 3 Timers, 2-ch DMA)
//    - Custom Mindset VDP (0x8320-0x8323) & GCP Blitter (0x8300-0x8301)
//    - Auxiliary Microcontrollers:
//        * System i8042 (0x8280-0x8283 @ 7.159 MHz): LEDs, Module ID, INT3, Kbd RX
//        * On-board Sound i8042 (0x82A0-0x82A3 @ 12.000 MHz) + Stereo Module (0x8080-0x80BF, ID 0x13)
//        * Keyboard/Mouse/Joystick i8749 (@ 6.000 MHz)
//    - IBM PC Hardware I/O Trap (0x0000-0x7FFF, 0x8040 DMA FIFO, 0x8048 IRQ clear)
//    - Intel i8272A Floppy Disk Controller (0x8050-0x8062, dual 360 KB DD drives)
//    - Unified multi-master Memory arbiter (DMA > GCP > CPU) & I/O arbiter (DMA > CPU)
//    - Mindset memory map:
//        0x00000 - 0x7FFFF : 256/512 KB System RAM (BRAM or MiSTer DDR3)
//        0xA0000 - 0xBFFFF : 32/128 KB Dual-Port VRAM (BRAM)
//        0xF0000 - 0xFFFFF :  32/64 KB BIOS ROM (BRAM, loaded via ioctl)
//    - Progressive 752x480 @ 59.94 Hz (640x400 active window) video timing
//============================================================================

`default_nettype none

module mindset_top #(
    parameter bit CPU_6MHZ_PACING = 1'b1,
    parameter bit USE_EXT_RAM     = 1'b0
) (
    input  logic        clk_sys,
    input  logic        reset,

    // ROM download interface (hps_io ioctl)
    //   Supports concatenated 38 KB M1001 boot.rom AND 70 KB Mindset II boot.rom on index 0:
    //     M1001 (38 KB):  0x0000-0x7FFF BIOS (32 KB), 0x8000-0x97FF Sys/Snd/Kbd MCUs (3x 2 KB)
    //     Mindset II (70 KB): 0x0000-0xFFFF BIOS (64 KB), 0x10000-0x117FF Sys/Snd/Kbd MCUs (3x 2 KB)
    //   and separate ioctl indices: 0=BIOS, 1=Sys, 2=Sound, 3=Kbd,
    //   4=Cart 1 ROM (0x80000-0x9FFFF, up to 128 KB),
    //   5=Cart 2 ROM (0xC0000-0xDFFFF, up to 128 KB),
    //   6=System MCU 32-byte battery-backed NVRAM (RAM[0x20-0x3F]),
    //   7=Cart 1 pure 64 KB NVRAM preload (keeps Cart 1 writable),
    //   8=Cart 2 pure 32 KB NVRAM preload (keeps Cart 2 writable),
    //   9=Cart 1 hybrid 4 KB NVRAM preload (0x90000),
    //   10=Cart 2 hybrid 4 KB NVRAM preload (0xD0000)
    input  logic        ioctl_download,
    input  logic [7:0]  ioctl_index,
    input  logic [24:0] ioctl_addr,
    input  logic [7:0]  ioctl_dout,
    input  logic        ioctl_wr,
    output logic        ioctl_wait,

    // HID & Configuration inputs
    input  logic [10:0] ps2_key,
    input  logic [24:0] ps2_mouse,
    input  logic [15:0] joystick_0,
    input  logic        mouse_port_a,   // 0=Mouse on Port B / Joy on A, 1=swapped
    input  logic        stereo_en,
    input  logic [15:0] beeper_hz,      // P2[5] buzzer pitch in Hz (0 = muted)
    input  logic        rs232_en,
    input  logic        sasi_en,
    input  logic        cf_en,          // CompactFlash module in Slot 4 (for XTIDE Universal BIOS)
    input  logic [1:0]  cart_nvram_en,
    input  logic        sys_nvram_en,   // 1 = battery-backed System MCU NVRAM/RTC (skip Power Fail)
    input  logic [1:0]  ram_cfg,        // 0=Auto by BIOS, 1=256 KB, 2=512 KB
    input  logic [1:0]  vram_cfg,       // 0=Auto by BIOS, 1=32 KB, 2=128 KB
    /* verilator lint_off UNUSEDSIGNAL */
    input  logic [64:0] rtc,            // MiSTer hps_io BCD RTC ([64]=toggle, [55:0]=dow..sec)
    /* verilator lint_on UNUSEDSIGNAL */
    input  logic [4:0]  sys_nvram_raddr,
    output logic [7:0]  sys_nvram_rdata,
    input  logic        cart_nv_rd_en,
    input  logic [1:0]  cart_nv_rd_sel, // 0=Cart1 64KB, 1=Cart1 4KB, 2=Cart2 32KB, 3=Cart2 4KB
    input  logic [15:0] cart_nv_rd_addr,
    output logic [7:0]  cart_nv_rd_data,
    input  logic        bk_nv_wr,       // MiSTer SD-backed NVRAM restore strobe (VD3)
    input  logic [1:0]  bk_nv_sel,      // 0=Sys 32B, 1=Cart1 4KB, 2=Cart2 4KB
    input  logic [11:0] bk_nv_addr,
    input  logic [7:0]  bk_nv_wdata,
    output logic        nv_dirty_pulse, // 1-clk pulse when persistent NVRAM is modified

    // External System RAM + Cart ROM/NVRAM interface (active when USE_EXT_RAM=1, e.g. MiSTer DDR3)
    output logic        ext_ram_req,
    output logic [19:1] ext_ram_addr,
    output logic        ext_ram_wr,
    output logic [1:0]  ext_ram_be,
    output logic [15:0] ext_ram_wdata,
    /* verilator lint_off UNUSEDSIGNAL */
    input  logic [15:0] ext_ram_rdata,
    input  logic        ext_ram_ack,
    /* verilator lint_on UNUSEDSIGNAL */

    // Optional Slot 1 RS-232 Serial pins (MiSTer UART_*)
    input  logic        uart_rxd,
    output logic        uart_txd,
    input  logic        uart_cts,
    output logic        uart_rts,
    input  logic        uart_dsr,
    output logic        uart_dtr,

    // Virtual Drive interface (MiSTer hps_io VDNUM=3, BLKSZ=2: 0=A:, 1=B:, 2=HD C:)
    input  logic [2:0]  img_mounted,
    input  logic        img_readonly,
    input  logic [63:0] img_size,
    output logic [31:0] sd_lba0,
    output logic [31:0] sd_lba1,
    output logic [31:0] sd_lba2,
    output logic [2:0]  sd_rd,
    output logic [2:0]  sd_wr,
    input  logic [2:0]  sd_ack,
    input  logic [8:0]  sd_buff_addr,
    input  logic [7:0]  sd_buff_dout,
    output logic [7:0]  sd_buff_din0,
    output logic [7:0]  sd_buff_din1,
    output logic [7:0]  sd_buff_din2,
    input  logic        sd_buff_wr,

    // Slot 4 CompactFlash card (its own hps_io virtual drive; sd_buff_* above are shared)
    input  logic        cf_img_mounted,
    output logic [31:0] cf_sd_lba,
    output logic        cf_sd_rd,
    output logic        cf_sd_wr,
    input  logic        cf_sd_ack,
    output logic [7:0]  cf_sd_buff_din,

    // External interrupt / DMA / timer hooks (for peripherals & testbenches)
    input  logic [3:0]  ext_int,
    input  logic [1:0]  ext_drq,
    input  logic [1:0]  tmrin,

    // Video output (28.636363 MHz pixel clock, 752x480 @ 59.94 Hz)
    output logic        ce_pix,
    output logic [7:0]  vga_r,
    output logic [7:0]  vga_g,
    output logic [7:0]  vga_b,
    output logic        vga_hs,
    output logic        vga_vs,
    output logic        vga_hblank,
    output logic        vga_vblank,
    output logic        vga_de,

    // Audio output (16-bit signed stereo)
    output logic [15:0] audio_l,
    output logic [15:0] audio_r,

    // Status LEDs
    output logic        led_red,
    output logic        led_yellow,
    output logic        led_green,
    output logic        led_fdd0,
    output logic        led_fdd1,
    output logic        led_hd,
    output logic        led_cf,

    // Debug / simulation observation ports
    output logic [19:0] dbg_bus_addr,
    output logic [15:0] dbg_bus_data,
    output logic        dbg_io_wr,
    output logic        dbg_io_rd,
    output logic        dbg_mem_wr,
    output logic [15:0] dbg_last_io_addr,
    output logic [15:0] dbg_last_io_data,
    output logic        dbg_cpu_halted,
    output logic        dbg_bios_64k,
    output logic [9:0]  dbg_vdp_dx,
    output logic [4:0]  dbg_kbd_backlog
);

    // -------------------------------------------------------------------------
    // Clocks
    // -------------------------------------------------------------------------
    /* verilator lint_off UNUSEDSIGNAL */
    logic ce_vdp_2x;
    logic ce_pix_native;
    logic ce_syscpu;
    logic ce_12m;
    logic ce_6m;
    logic ce_fdc;
    /* verilator lint_on UNUSEDSIGNAL */

    mindset_clocks clocks (
        .clk_sys   (clk_sys),
        .reset     (reset),
        .ce_vdp_2x (ce_vdp_2x),
        .ce_pix    (ce_pix_native),
        .ce_syscpu (ce_syscpu),
        .ce_12m    (ce_12m),
        .ce_6m     (ce_6m),
        .ce_fdc    (ce_fdc)
    );

    // Hold CPU + PCB + MCUs in reset while any ROM, Cart, or NVRAM (indices 0..8) is downloading
    /* verilator lint_off SYNCASYNCNET */
    logic cpu_reset;
    /* verilator lint_on SYNCASYNCNET */
    always_ff @(posedge clk_sys) begin
        if (reset)
            cpu_reset <= 1'b1;
        else
            cpu_reset <= ioctl_download && (ioctl_index[5:0] <= 6'd10);
    end

    // -------------------------------------------------------------------------
    // s80x86 CPU Core
    // -------------------------------------------------------------------------
    logic [19:1] instr_m_addr;
    logic [15:0] instr_m_data_in;
    logic        instr_m_access;
    logic        instr_m_ack;

    logic [19:1] data_m_addr;
    logic [15:0] data_m_data_in;
    logic [15:0] data_m_data_out;
    logic        data_m_access;
    logic        data_m_ack;
    logic        data_m_wr_en;
    logic [1:0]  data_m_bytesel;
    logic        d_io;

    logic        pcb_cpu_intr;
    logic [7:0]  pcb_cpu_irq;
    logic        cpu_inta;
    /* verilator lint_off UNUSEDSIGNAL */
    logic        cpu_lock;
    logic        debug_stopped;
    logic [15:0] debug_val;
    logic [1:0]  pcb_tmrout;
    /* verilator lint_on UNUSEDSIGNAL */

    logic        cpu_pace_hold;
    logic        cpu_insn_start;
    logic        cpu_branch_flush;
    logic        cpu_pace_rep_hold;
    logic [5:0]  cpu_pace_extra;

    // Authentic 6.000 MHz Intel 80186 execution pacing:
    //   The Mindset 80186 runs at CLKOUT = 6.000 MHz (12 MHz / 2) with
    //   integrated timers at CLKOUT / 4 = 1.500 MHz (ce_6m / 4).
    //   Without pacing, s80x86 at 28.636 MHz executes ~12-18x faster than
    //   the 1.5 MHz timers, causing BIOS POST "System Timer Test Failed"
    //   (software timeout / timer-ratio loops expire before the timer ticks).
    //   Budget per architectural event in 6.000 MHz clock ticks (ce_6m):
    //     - Instruction decode/execute base : +5 clocks
    //     - Taken branch / prefetch flush   : +10 clocks (LOOP/JMP/CALL ~15 clks on 80186)
    //     - CPU data/I/O/PCB bus cycle      : +4 clocks (80186 T1-T4)
    //     - Long instructions               : what Intel's data sheet has beyond
    //       that (cpu_pace_extra: MUL, DIV, shifts, INT, IRET, REP strings)
    //   The budget is paid before the next instruction starts. A REP string
    //   instruction also pays before each memory access, all but 3 clocks. They
    //   let the access start early, so that its latency does not add up.
    logic [6:0]  cpu_pace_cnt;
    logic [6:0]  pace_add;
    logic [7:0]  pace_next;

    always_comb begin
        pace_add  = (cpu_insn_start   ? 7'd5  : 7'd0)
                  + (cpu_branch_flush ? 7'd10 : 7'd0)
                  + (data_m_ack       ? 7'd4  : 7'd0)
                  + {1'b0, cpu_pace_extra};
        pace_next = {1'b0, cpu_pace_cnt} + {1'b0, pace_add};
        if (ce_6m && (cpu_pace_cnt != 7'd0))
            pace_next = pace_next - 8'd1;
        if (pace_next[7])
            pace_next = 8'd127;
    end

    always_ff @(posedge clk_sys) begin
        if (cpu_reset)
            cpu_pace_cnt <= 7'd0;
        else if (CPU_6MHZ_PACING)
            cpu_pace_cnt <= pace_next[6:0];
        else
            cpu_pace_cnt <= 7'd0;
    end

    assign cpu_pace_hold     = CPU_6MHZ_PACING && (cpu_pace_cnt != 7'd0);
    assign cpu_pace_rep_hold = CPU_6MHZ_PACING && (cpu_pace_cnt[6:2] != 5'd0);

    logic        esc_trap;  // RELREG bit 15: ESC opcodes raise INT 7
    logic        trap_nmi;  // PC I/O trap read -> NMI (INT 02h)

    Core cpu (
        .clk              (clk_sys),
        .reset            (cpu_reset),
        .nmi              (trap_nmi),
        .intr             (pcb_cpu_intr),
        .irq              (pcb_cpu_irq),
        .inta             (cpu_inta),
        .trap_escape      (esc_trap),
        .instr_m_addr     (instr_m_addr),
        .instr_m_data_in  (instr_m_data_in),
        .instr_m_access   (instr_m_access),
        .instr_m_ack      (instr_m_ack),
        .data_m_addr      (data_m_addr),
        .data_m_data_in   (data_m_data_in),
        .data_m_data_out  (data_m_data_out),
        .data_m_access    (data_m_access),
        .data_m_ack       (data_m_ack),
        .data_m_wr_en     (data_m_wr_en),
        .data_m_bytesel   (data_m_bytesel),
        .d_io             (d_io),
        .lock             (cpu_lock),
        .debug_stopped    (debug_stopped),
        .debug_seize      (1'b0),
        .debug_addr       (8'h00),
        .debug_run        (1'b0),
        .debug_val        (debug_val),
        .debug_wr_val     (16'h0000),
        .debug_wr_en      (1'b0),
        .pace_hold        (cpu_pace_hold),
        .pace_rep_hold    (cpu_pace_rep_hold),
        .cpu_insn_start   (cpu_insn_start),
        .cpu_branch_flush (cpu_branch_flush),
        .cpu_pace_extra   (cpu_pace_extra)
    );

    // -------------------------------------------------------------------------
    // Intel 80186 Integrated Peripheral Control Block (PCB)
    // -------------------------------------------------------------------------
    logic        reloc_is_mem;
    logic [11:0] reloc_base;

    logic        pcb_io_match;
    logic        pcb_mem_match;
    logic        cpu_pcb_access;
    logic [15:0] pcb_rdata;
    logic        pcb_ack;

    assign pcb_io_match   = !reloc_is_mem && d_io  && (data_m_addr[15:8] == reloc_base[7:0]);
    assign pcb_mem_match  =  reloc_is_mem && !d_io && (data_m_addr[19:8] == reloc_base[11:0]);

    // DMA bus-master wires from PCB
    logic        dma_req;
    logic        dma_is_io;
    logic [19:1] dma_addr;
    logic        dma_wr_en;
    logic [1:0]  dma_bytesel;
    logic [15:0] dma_wdata;
    logic [15:0] dma_rdata;
    logic        dma_ack;
    logic        dma_unsync_active;

    assign cpu_pcb_access = data_m_access && (pcb_io_match || pcb_mem_match) && !dma_unsync_active;

    logic        vdp_irq_vblank;
    logic        vdp_irq_scanline;
    logic        syscpu_int3;
    logic        fdc_int;
    logic        fdc_drq;
    logic        trap_int;
    logic        trap_drq;
    logic        rs232_uart_irq;
    logic        gcp_irq;

    logic [3:0]  pcb_ext_int;
    logic [1:0]  pcb_ext_drq;
    assign pcb_ext_int = {
        ext_int[3] | syscpu_int3 | gcp_irq,
        ext_int[2] | vdp_irq_scanline,
        ext_int[1] | vdp_irq_vblank,
        ext_int[0] | fdc_int | trap_int | rs232_uart_irq
    };
    assign pcb_ext_drq = {
        ext_drq[1] | fdc_drq | trap_drq,
        ext_drq[0]
    };

    i80186_pcb pcb (
        .clk               (clk_sys),
        .reset             (cpu_reset),
        .ce_6m             (ce_6m),
        .reg_access        (cpu_pcb_access),
        .reg_wr_en         (data_m_wr_en),
        .reg_bytesel       (data_m_bytesel),
        .reg_addr          (data_m_addr[7:1]),
        .reg_wdata         (data_m_data_out),
        .reg_rdata         (pcb_rdata),
        .reg_ack           (pcb_ack),
        .reloc_is_mem      (reloc_is_mem),
        .reloc_base        (reloc_base),
        .esc_trap          (esc_trap),
        .cpu_intr          (pcb_cpu_intr),
        .cpu_irq           (pcb_cpu_irq),
        .cpu_inta          (cpu_inta),
        .ext_int           (pcb_ext_int),
        .nmi               (trap_nmi),
        .tmrin             (tmrin),
        .tmrout            (pcb_tmrout),
        .ext_drq           (pcb_ext_drq),
        .dma_req           (dma_req),
        .dma_is_io         (dma_is_io),
        .dma_addr          (dma_addr),
        .dma_wr_en         (dma_wr_en),
        .dma_bytesel       (dma_bytesel),
        .dma_wdata         (dma_wdata),
        .dma_rdata         (dma_rdata),
        .dma_ack           (dma_ack),
        .dma_unsync_active (dma_unsync_active)
    );

    // Route CPU data bus between PCB, External I/O, and Data Memory
    logic        cpu_dmem_access;
    logic        cpu_dmem_ack;
    logic [15:0] cpu_dmem_rdata;

    logic        cpu_io_access;
    logic        cpu_io_ack;
    logic [15:0] cpu_io_rdata;

    assign cpu_dmem_access = data_m_access && !d_io && !pcb_mem_match;
    assign cpu_io_access   = data_m_access &&  d_io && !pcb_io_match;

    assign data_m_ack = pcb_ack | cpu_io_ack | cpu_dmem_ack;

    always_comb begin
        if (pcb_ack)
            data_m_data_in = pcb_rdata;
        else if (cpu_io_ack)
            data_m_data_in = cpu_io_rdata;
        else
            data_m_data_in = cpu_dmem_rdata;
    end

    // -------------------------------------------------------------------------
    // CPU Instruction / Data Memory Arbiter
    // -------------------------------------------------------------------------
    logic [19:1] cpu_mem_addr;
    logic [15:0] cpu_mem_rdata;
    logic [15:0] cpu_mem_wdata;
    logic        cpu_mem_access;
    logic        cpu_mem_ack;
    logic        cpu_mem_wr_en;
    logic [1:0]  cpu_mem_bytesel;
    /* verilator lint_off UNUSEDSIGNAL */
    logic        cpu_mem_q_b;
    /* verilator lint_on UNUSEDSIGNAL */

    MemArbiter cpu_mem_arbiter (
        .clk          (clk_sys),
        .reset        (cpu_reset),
        .a_m_addr     (instr_m_addr),
        .a_m_data_in  (instr_m_data_in),
        .a_m_data_out (16'h0000),
        .a_m_access   (instr_m_access),
        .a_m_ack      (instr_m_ack),
        .a_m_wr_en    (1'b0),
        .a_m_bytesel  (2'b11),
        .b_m_addr     (data_m_addr),
        .b_m_data_in  (cpu_dmem_rdata),
        .b_m_data_out (data_m_data_out),
        .b_m_access   (cpu_dmem_access),
        .b_m_ack      (cpu_dmem_ack),
        .b_m_wr_en    (data_m_wr_en),
        .b_m_bytesel  (data_m_bytesel),
        .q_m_addr     (cpu_mem_addr),
        .q_m_data_in  (cpu_mem_rdata),
        .q_m_data_out (cpu_mem_wdata),
        .q_m_access   (cpu_mem_access),
        .q_m_ack      (cpu_mem_ack),
        .q_m_wr_en    (cpu_mem_wr_en),
        .q_m_bytesel  (cpu_mem_bytesel),
        .q_b          (cpu_mem_q_b)
    );

    // -------------------------------------------------------------------------
    // Unified Multi-Master System Memory Arbiter (DMA > GCP > CPU)
    // -------------------------------------------------------------------------
    logic        gcp_mem_req;
    logic [19:1] gcp_mem_addr;
    logic        gcp_mem_wr_en;
    logic [1:0]  gcp_mem_bytesel;
    logic [15:0] gcp_mem_wdata;
    logic        gcp_mem_ack;
    /* verilator lint_off UNUSEDSIGNAL */
    logic        gcp_busy;
    /* verilator lint_on UNUSEDSIGNAL */

    logic dma_mem_req;
    assign dma_mem_req = dma_req && !dma_is_io;

    typedef enum logic [1:0] {
        MEM_OWNER_NONE = 2'd0,
        MEM_OWNER_DMA  = 2'd1,
        MEM_OWNER_GCP  = 2'd2,
        MEM_OWNER_CPU  = 2'd3
    } mem_owner_t;

    mem_owner_t  mem_owner_r;
    logic        mem_busy;
    mem_owner_t  mem_grant_comb;

    always_comb begin
        if (mem_busy)
            mem_grant_comb = MEM_OWNER_NONE;
        else if (dma_mem_req)
            mem_grant_comb = MEM_OWNER_DMA;
        else if (gcp_mem_req)
            mem_grant_comb = MEM_OWNER_GCP;
        else if (cpu_mem_access && !dma_unsync_active)
            mem_grant_comb = MEM_OWNER_CPU;
        else
            mem_grant_comb = MEM_OWNER_NONE;
    end

    logic        mem_access;
    logic [19:1] mem_addr;
    logic        mem_wr_en;
    logic [1:0]  mem_bytesel;
    logic [15:0] mem_wdata;
    logic [15:0] mem_rdata;

    always_comb begin
        mem_access  = (mem_grant_comb != MEM_OWNER_NONE);
        case (mem_grant_comb)
            MEM_OWNER_DMA: begin
                mem_addr    = dma_addr;
                mem_wr_en   = dma_wr_en;
                mem_bytesel = dma_bytesel;
                mem_wdata   = dma_wdata;
            end
            MEM_OWNER_GCP: begin
                mem_addr    = gcp_mem_addr;
                mem_wr_en   = gcp_mem_wr_en;
                mem_bytesel = gcp_mem_bytesel;
                mem_wdata   = gcp_mem_wdata;
            end
            default: begin
                mem_addr    = cpu_mem_addr;
                mem_wr_en   = cpu_mem_wr_en;
                mem_bytesel = cpu_mem_bytesel;
                mem_wdata   = cpu_mem_wdata;
            end
        endcase
    end

    logic        mem_done;
    logic [2:0]  mem_region_r;
    logic        dma_mem_ack;
    assign dma_mem_ack   = mem_done && (mem_owner_r == MEM_OWNER_DMA);
    assign gcp_mem_ack   = mem_done && (mem_owner_r == MEM_OWNER_GCP);
    assign cpu_mem_ack   = mem_done && (mem_owner_r == MEM_OWNER_CPU);
    assign cpu_mem_rdata = mem_rdata;

    // -------------------------------------------------------------------------
    // Mindset Memory Map (16-bit word-addressed BRAMs / DDR3 System RAM)
    //   0x00000 - 0x7FFFF : 256/512 KB System RAM (BRAM or external DDR3)
    //   0x80000 - 0x8FFFF :  64 KB Front Cart 1 ROM / NVRAM (Left slot)
    //   0x90000 - 0x9FFFF :   4 KB Front Cart 1 Hybrid NVRAM (mirrored in 64 KB)
    //   0xA0000 - 0xBFFFF : 32/128 KB Video RAM (dual-port, port 0x8200 [0] + VDP wreg 5 [11] select bank)
    //   0xC0000 - 0xCFFFF :  32 KB Front Cart 2 ROM / NVRAM (Right slot, mirrored)
    //   0xD0000 - 0xDFFFF :   4 KB Front Cart 2 Hybrid NVRAM (mirrored in 64 KB)
    //   0xF0000 - 0xFFFFF :  32/64 KB BIOS ROM (auto-sized from ioctl_index == 0)
    // -------------------------------------------------------------------------
    logic bios_is_64k;
    always_ff @(posedge clk_sys) begin
        // Persist across soft reset; update only when index 0 BIOS is downloaded
        if (ioctl_download && ioctl_wr && (ioctl_index == 8'd0)) begin
            if (ioctl_addr == 25'd0)
                bios_is_64k <= 1'b0;
            else if (ioctl_addr >= 25'h09800)
                bios_is_64k <= 1'b1;
        end
    end
    assign dbg_bios_64k = bios_is_64k;

    logic eff_ram_512k;
    logic eff_vram_128k;
    assign eff_ram_512k  = (ram_cfg == 2'd0)  ? bios_is_64k : (ram_cfg == 2'd2);
    assign eff_vram_128k = (vram_cfg == 2'd0) ? bios_is_64k : (vram_cfg == 2'd2);

    logic sel_ram;
    logic sel_vram;
    logic sel_rom;
    logic sel_cart1;
    logic sel_cart1_nv;
    logic sel_cart2;
    logic sel_cart2_nv;
    logic cart1_loaded;
    logic cart1_is_128k;
    logic cart2_loaded;
    logic cart2_is_64k;
    logic cart2_is_128k;

    assign sel_ram      = eff_ram_512k  ? (mem_addr[19] == 1'b0)       : (mem_addr[19:18] == 2'b00);
    assign sel_cart1    = ((mem_addr[19:16] == 4'h8) && (cart1_loaded || cart_nvram_en[0])) ||
                          ((mem_addr[19:16] == 4'h9) && cart1_loaded && cart1_is_128k);
    assign sel_cart1_nv = (mem_addr[19:16] == 4'h9) && cart1_loaded && !cart1_is_128k && cart_nvram_en[0];
    assign sel_vram     = eff_vram_128k ? (mem_addr[19:17] == 3'b101)  : (mem_addr[19:15] == 5'b10111);
    assign sel_cart2    = ((mem_addr[19:16] == 4'hC) && (cart2_loaded || cart_nvram_en[1])) ||
                          ((mem_addr[19:16] == 4'hD) && cart2_loaded && cart2_is_128k);
    assign sel_cart2_nv = (mem_addr[19:16] == 4'hD) && cart2_loaded && !cart2_is_128k && cart_nvram_en[1];
    assign sel_rom      = bios_is_64k  ? (mem_addr[19:16] == 4'hF) : (mem_addr[19:15] == 5'b11111);

    // 256/512 KB System RAM + 128 KB Cart 1/2 (on-chip BRAM for simulation, or external DDR3 on MiSTer)
    logic [18:1] ram_word_addr;
    logic [7:0]  ram_q_lo, ram_q_hi;
    logic [7:0]  cart1_q_lo, cart1_q_hi;
    logic [7:0]  cart2_q_lo, cart2_q_hi;
    logic [15:0] cart1_word_addr, cart2_word_addr;
    logic        cart1_cpu_wr, cart2_cpu_wr;
    logic        sel_cart1_ext_op, sel_cart2_ext_op;
    assign ram_word_addr    = eff_ram_512k ? mem_addr[18:1] : {1'b0, mem_addr[17:1]};
    assign cart1_word_addr  = mem_addr[16:1];
    assign cart2_word_addr  = (cart2_loaded && cart2_is_64k) ? mem_addr[16:1] : {2'b00, mem_addr[14:1]};
    assign cart1_cpu_wr     = mem_access && sel_cart1 && !mem_addr[16] && mem_wr_en && !cart1_loaded && cart_nvram_en[0];
    assign cart2_cpu_wr     = mem_access && sel_cart2 && !mem_addr[16] && mem_wr_en && !cart2_loaded && cart_nvram_en[1];
    assign sel_cart1_ext_op = sel_cart1 && (!mem_wr_en || cart1_cpu_wr);
    assign sel_cart2_ext_op = sel_cart2 && (!mem_wr_en || cart2_cpu_wr);

    // 32/128 KB Dual-Port Video RAM (Port A: CPU/DMA/GCP, Port B: VDP scanout)
    logic [7:0]  vram_lo [0:65535];
    logic [7:0]  vram_hi [0:65535];
    logic [7:0]  vram_q_lo, vram_q_hi;
    logic [13:0] vdp_vram_addr;
    logic        vdp_vram_bank_hi;
    logic        vdp_vram_64k_hi;
    logic [15:0] vdp_vram_addr_full;
    logic [15:0] vdp_vram_data;

    assign vdp_vram_addr_full = {eff_vram_128k ? {vdp_vram_64k_hi, vdp_vram_bank_hi} : 2'b11, vdp_vram_addr};

    always_ff @(posedge clk_sys) begin
        if (mem_access && sel_vram && mem_wr_en && mem_bytesel[0])
            vram_lo[mem_addr[16:1]] <= mem_wdata[7:0];
        vram_q_lo <= vram_lo[mem_addr[16:1]];
    end

    always_ff @(posedge clk_sys) begin
        if (mem_access && sel_vram && mem_wr_en && mem_bytesel[1])
            vram_hi[mem_addr[16:1]] <= mem_wdata[15:8];
        vram_q_hi <= vram_hi[mem_addr[16:1]];
    end

    always_ff @(posedge clk_sys) begin
        vdp_vram_data <= {vram_hi[vdp_vram_addr_full], vram_lo[vdp_vram_addr_full]};
    end

    // 32/64 KB BIOS ROM + 3x 2 KB MCU ROMs (writable via ioctl_download)
    logic [7:0]  bios_rom_lo [0:32767];
    logic [7:0]  bios_rom_hi [0:32767];
    logic [7:0]  rom_q_lo, rom_q_hi;
    logic [14:0] bios_rd_addr;
    logic        bios_dl_wr;
    logic        syscpu_rom_wr;
    logic        sndcpu_rom_wr;
    logic        kbdcpu_rom_wr;
    logic        cart1_dl_wr;
    logic        cart1_pure_nv_dl_wr;
    logic        cart1_nv_dl_wr;
    logic        cart2_dl_wr;
    logic        cart2_pure_nv_dl_wr;
    logic        cart2_nv_dl_wr;
    logic        sys_nvram_dl_wr;

    assign bios_rd_addr        = bios_is_64k ? mem_addr[15:1] : {1'b0, mem_addr[14:1]};
    assign bios_dl_wr          = ioctl_download && ioctl_wr && (ioctl_index == 8'd0) && (ioctl_addr[24:16] == 9'd0);
    assign syscpu_rom_wr       = ioctl_download && ioctl_wr && (
                                     ((ioctl_index == 8'd0) && ((ioctl_addr[24:11] == 14'h0010) || (ioctl_addr[24:11] == 14'h0020))) ||
                                     ((ioctl_index == 8'd1) && (ioctl_addr[24:11] == 14'd0))
                                 );
    assign sndcpu_rom_wr       = ioctl_download && ioctl_wr && (
                                     ((ioctl_index == 8'd0) && ((ioctl_addr[24:11] == 14'h0011) || (ioctl_addr[24:11] == 14'h0021))) ||
                                     ((ioctl_index == 8'd2) && (ioctl_addr[24:11] == 14'd0))
                                 );
    assign kbdcpu_rom_wr       = ioctl_download && ioctl_wr && (
                                     ((ioctl_index == 8'd0) && ((ioctl_addr[24:11] == 14'h0012) || (ioctl_addr[24:11] == 14'h0022))) ||
                                     ((ioctl_index == 8'd3) && (ioctl_addr[24:11] == 14'd0))
                                 );
    assign cart1_dl_wr         = ioctl_download && ioctl_wr && (ioctl_index[5:0] == 6'd4)  && (ioctl_addr[24:17] == 8'd0);
    assign cart2_dl_wr         = ioctl_download && ioctl_wr && (ioctl_index[5:0] == 6'd5)  && (ioctl_addr[24:17] == 8'd0);
    assign sys_nvram_dl_wr     = ioctl_download && ioctl_wr && (ioctl_index[5:0] == 6'd6)  && (ioctl_addr[24:5]  == 20'd0);
    assign cart1_pure_nv_dl_wr = ioctl_download && ioctl_wr && (ioctl_index[5:0] == 6'd7)  && (ioctl_addr[24:16] == 9'd0);
    assign cart2_pure_nv_dl_wr = ioctl_download && ioctl_wr && (ioctl_index[5:0] == 6'd8)  && (ioctl_addr[24:15] == 10'd0);
    assign cart1_nv_dl_wr      = ioctl_download && ioctl_wr && (ioctl_index[5:0] == 6'd9)  && (ioctl_addr[24:12] == 13'h0000);
    assign cart2_nv_dl_wr      = ioctl_download && ioctl_wr && (ioctl_index[5:0] == 6'd10) && (ioctl_addr[24:12] == 13'h0000);

    always_ff @(posedge clk_sys) begin
        if (cart1_dl_wr) begin
            cart1_loaded <= 1'b1;
            if (ioctl_addr == 25'd0)
                cart1_is_128k <= 1'b0;
            else if (ioctl_addr[16])
                cart1_is_128k <= 1'b1;
        end
        if (cart2_dl_wr) begin
            cart2_loaded <= 1'b1;
            if (ioctl_addr == 25'd0) begin
                cart2_is_64k  <= 1'b0;
                cart2_is_128k <= 1'b0;
            end else begin
                if (ioctl_addr[15] || ioctl_addr[16])
                    cart2_is_64k <= 1'b1;
                if (ioctl_addr[16])
                    cart2_is_128k <= 1'b1;
            end
        end
    end

    generate
        if (!USE_EXT_RAM) begin : g_internal_ram
            logic [7:0] sys_ram_lo [0:262143];
            logic [7:0] sys_ram_hi [0:262143];

            always_ff @(posedge clk_sys) begin
                if (mem_access && sel_ram && mem_wr_en && mem_bytesel[0])
                    sys_ram_lo[ram_word_addr] <= mem_wdata[7:0];
                ram_q_lo <= sys_ram_lo[ram_word_addr];
            end

            always_ff @(posedge clk_sys) begin
                if (mem_access && sel_ram && mem_wr_en && mem_bytesel[1])
                    sys_ram_hi[ram_word_addr] <= mem_wdata[15:8];
                ram_q_hi <= sys_ram_hi[ram_word_addr];
            end

            // Front Cartridge Slot 1 (Left): 128 KB ROM (0x80000-0x9FFFF) / 64 KB Pure NVRAM (0x80000-0x8FFFF)
            logic [7:0]  cart1_lo [0:65535];
            logic [7:0]  cart1_hi [0:65535];
            logic [15:0] cart1_raddr;
            assign cart1_raddr = cart_nv_rd_en ? {1'b0, cart_nv_rd_addr[15:1]} : cart1_word_addr;

            always_ff @(posedge clk_sys) begin
                if ((cart1_dl_wr || cart1_pure_nv_dl_wr) && !ioctl_addr[0])
                    cart1_lo[ioctl_addr[16:1]] <= ioctl_dout;
                else if (cart1_cpu_wr && mem_bytesel[0])
                    cart1_lo[cart1_word_addr] <= mem_wdata[7:0];
                cart1_q_lo <= cart1_lo[cart1_raddr];
            end

            always_ff @(posedge clk_sys) begin
                if ((cart1_dl_wr || cart1_pure_nv_dl_wr) && ioctl_addr[0])
                    cart1_hi[ioctl_addr[16:1]] <= ioctl_dout;
                else if (cart1_cpu_wr && mem_bytesel[1])
                    cart1_hi[cart1_word_addr] <= mem_wdata[15:8];
                cart1_q_hi <= cart1_hi[cart1_raddr];
            end

            // Front Cartridge Slot 2 (Right): 128 KB ROM (0xC0000-0xDFFFF) / 32 KB Pure NVRAM (0xC0000-0xC7FFF)
            logic [7:0]  cart2_lo [0:65535];
            logic [7:0]  cart2_hi [0:65535];
            logic [15:0] cart2_raddr;
            assign cart2_raddr = cart_nv_rd_en ? {2'b00, cart_nv_rd_addr[14:1]} : cart2_word_addr;

            always_ff @(posedge clk_sys) begin
                if ((cart2_dl_wr || cart2_pure_nv_dl_wr) && !ioctl_addr[0])
                    cart2_lo[ioctl_addr[16:1]] <= ioctl_dout;
                else if (cart2_cpu_wr && mem_bytesel[0])
                    cart2_lo[cart2_word_addr] <= mem_wdata[7:0];
                cart2_q_lo <= cart2_lo[cart2_raddr];
            end

            always_ff @(posedge clk_sys) begin
                if ((cart2_dl_wr || cart2_pure_nv_dl_wr) && ioctl_addr[0])
                    cart2_hi[ioctl_addr[16:1]] <= ioctl_dout;
                else if (cart2_cpu_wr && mem_bytesel[1])
                    cart2_hi[cart2_word_addr] <= mem_wdata[15:8];
                cart2_q_hi <= cart2_hi[cart2_raddr];
            end

            assign ioctl_wait    = 1'b0;
            assign ext_ram_req   = 1'b0;
            assign ext_ram_addr  = 19'd0;
            assign ext_ram_wr    = 1'b0;
            assign ext_ram_be    = 2'b00;
            assign ext_ram_wdata = 16'h0000;
        end else begin : g_external_ram
            // Single-byte DDR3 download FSM for Cart 1/2 ROM & pure NVRAM (saves 96 M10K blocks on DE10-Nano)
            logic        ext_dl_wr;
            logic        ext_dl_active;
            logic        ext_dl_req;
            logic [19:1] ext_dl_addr;
            logic [1:0]  ext_dl_be;
            logic [15:0] ext_dl_wdata;
            logic        sel_ext_cpu;

            assign ext_dl_wr = cart1_dl_wr || cart2_dl_wr || cart1_pure_nv_dl_wr || cart2_pure_nv_dl_wr;

            always_ff @(posedge clk_sys) begin
                if (reset) begin
                    ext_dl_active <= 1'b0;
                    ext_dl_req    <= 1'b0;
                    ext_dl_addr   <= 19'd0;
                    ext_dl_be     <= 2'b00;
                    ext_dl_wdata  <= 16'h0000;
                end else begin
                    ext_dl_req <= 1'b0;
                    if (ext_dl_wr) begin
                        ext_dl_active <= 1'b1;
                        ext_dl_req    <= 1'b1;
                        ext_dl_addr   <= (cart1_dl_wr || cart1_pure_nv_dl_wr)
                                         ? {3'b100, ioctl_addr[16:1]}
                                         : {3'b110, ioctl_addr[16:1]};
                        ext_dl_be     <= ioctl_addr[0] ? 2'b10 : 2'b01;
                        ext_dl_wdata  <= {ioctl_dout, ioctl_dout};
                    end else if (ext_dl_active && ext_ram_ack) begin
                        ext_dl_active <= 1'b0;
                    end
                end
            end

            assign ioctl_wait  = ext_dl_active || ext_dl_wr;
            assign sel_ext_cpu = sel_ram || sel_cart1_ext_op || sel_cart2_ext_op;

            assign ext_ram_req   = ext_dl_active ? ext_dl_req : (!cpu_reset && mem_access && sel_ext_cpu);
            assign ext_ram_addr  = ext_dl_active ? ext_dl_addr
                                 : sel_ram       ? {1'b0, ram_word_addr}
                                 : sel_cart1     ? {3'b100, cart1_word_addr}
                                                 : {3'b110, cart2_word_addr};
            assign ext_ram_wr    = ext_dl_active ? 1'b1
                                 : sel_ram       ? mem_wr_en
                                 : sel_cart1     ? cart1_cpu_wr
                                                 : cart2_cpu_wr;
            assign ext_ram_be    = ext_dl_active ? ext_dl_be : mem_bytesel;
            assign ext_ram_wdata = ext_dl_active ? ext_dl_wdata : mem_wdata;

            assign {ram_q_hi,   ram_q_lo}   = ext_ram_rdata;
            assign {cart1_q_hi, cart1_q_lo} = ext_ram_rdata;
            assign {cart2_q_hi, cart2_q_lo} = ext_ram_rdata;

            /* verilator lint_off UNUSEDSIGNAL */
            logic [3:0] unused_cart_nv_rd_hi;
            assign unused_cart_nv_rd_hi = cart_nv_rd_addr[15:12];
            /* verilator lint_on UNUSEDSIGNAL */
        end
    endgenerate

    always_ff @(posedge clk_sys) begin
        if (bios_dl_wr && !ioctl_addr[0])
            bios_rom_lo[ioctl_addr[15:1]] <= ioctl_dout;
        rom_q_lo <= bios_rom_lo[bios_rd_addr];
    end

    always_ff @(posedge clk_sys) begin
        if (bios_dl_wr && ioctl_addr[0])
            bios_rom_hi[ioctl_addr[15:1]] <= ioctl_dout;
        rom_q_hi <= bios_rom_hi[bios_rd_addr];
    end

    // Front Cartridge Slot 1 (Left): 4 KB Hybrid NVRAM (0x90000-0x90FFF)
    logic [7:0]  cart1_nv_lo [0:2047];
    logic [7:0]  cart1_nv_hi [0:2047];
    logic [7:0]  cart1_nv_q_lo, cart1_nv_q_hi;
    logic [10:0] cart1_nv_raddr;
    assign cart1_nv_raddr = cart_nv_rd_en ? cart_nv_rd_addr[11:1] : mem_addr[11:1];

    logic        cart1_bk_wr, cart2_bk_wr;
    assign cart1_bk_wr = bk_nv_wr && (bk_nv_sel == 2'd1);
    assign cart2_bk_wr = bk_nv_wr && (bk_nv_sel == 2'd2);

    always_ff @(posedge clk_sys) begin
        if (cart1_nv_dl_wr && !ioctl_addr[0])
            cart1_nv_lo[ioctl_addr[11:1]] <= ioctl_dout;
        else if (cart1_bk_wr && !bk_nv_addr[0])
            cart1_nv_lo[bk_nv_addr[11:1]] <= bk_nv_wdata;
        else if (mem_access && sel_cart1_nv && mem_wr_en && mem_bytesel[0])
            cart1_nv_lo[mem_addr[11:1]] <= mem_wdata[7:0];
        cart1_nv_q_lo <= cart1_nv_lo[cart1_nv_raddr];
    end

    always_ff @(posedge clk_sys) begin
        if (cart1_nv_dl_wr && ioctl_addr[0])
            cart1_nv_hi[ioctl_addr[11:1]] <= ioctl_dout;
        else if (cart1_bk_wr && bk_nv_addr[0])
            cart1_nv_hi[bk_nv_addr[11:1]] <= bk_nv_wdata;
        else if (mem_access && sel_cart1_nv && mem_wr_en && mem_bytesel[1])
            cart1_nv_hi[mem_addr[11:1]] <= mem_wdata[15:8];
        cart1_nv_q_hi <= cart1_nv_hi[cart1_nv_raddr];
    end

    // Front Cartridge Slot 2 (Right): 4 KB Hybrid NVRAM (0xD0000-0xD0FFF)
    logic [7:0]  cart2_nv_lo [0:2047];
    logic [7:0]  cart2_nv_hi [0:2047];
    logic [7:0]  cart2_nv_q_lo, cart2_nv_q_hi;
    logic [10:0] cart2_nv_raddr;
    assign cart2_nv_raddr = cart_nv_rd_en ? cart_nv_rd_addr[11:1] : mem_addr[11:1];

    always_ff @(posedge clk_sys) begin
        if (cart2_nv_dl_wr && !ioctl_addr[0])
            cart2_nv_lo[ioctl_addr[11:1]] <= ioctl_dout;
        else if (cart2_bk_wr && !bk_nv_addr[0])
            cart2_nv_lo[bk_nv_addr[11:1]] <= bk_nv_wdata;
        else if (mem_access && sel_cart2_nv && mem_wr_en && mem_bytesel[0])
            cart2_nv_lo[mem_addr[11:1]] <= mem_wdata[7:0];
        cart2_nv_q_lo <= cart2_nv_lo[cart2_nv_raddr];
    end

    always_ff @(posedge clk_sys) begin
        if (cart2_nv_dl_wr && ioctl_addr[0])
            cart2_nv_hi[ioctl_addr[11:1]] <= ioctl_dout;
        else if (cart2_bk_wr && bk_nv_addr[0])
            cart2_nv_hi[bk_nv_addr[11:1]] <= bk_nv_wdata;
        else if (mem_access && sel_cart2_nv && mem_wr_en && mem_bytesel[1])
            cart2_nv_hi[mem_addr[11:1]] <= mem_wdata[15:8];
        cart2_nv_q_hi <= cart2_nv_hi[cart2_nv_raddr];
    end

    // Synchronous Cart 1/2 NVRAM readback mux (used by simulator exit save; tied off on MiSTer)
    logic [1:0] cart_nv_rd_sel_r;
    logic       cart_nv_rd_odd_r;
    always_ff @(posedge clk_sys) begin
        cart_nv_rd_sel_r <= cart_nv_rd_sel;
        cart_nv_rd_odd_r <= cart_nv_rd_addr[0];
    end

    always_comb begin
        case (cart_nv_rd_sel_r)
            2'd0:    cart_nv_rd_data = cart_nv_rd_odd_r ? cart1_q_hi    : cart1_q_lo;
            2'd1:    cart_nv_rd_data = cart_nv_rd_odd_r ? cart1_nv_q_hi : cart1_nv_q_lo;
            2'd2:    cart_nv_rd_data = cart_nv_rd_odd_r ? cart2_q_hi    : cart2_q_lo;
            default: cart_nv_rd_data = cart_nv_rd_odd_r ? cart2_nv_q_hi : cart2_nv_q_lo;
        endcase
    end

    // Memory arbiter busy + region tracking (1-cycle BRAM, multi-cycle DDR3 when USE_EXT_RAM=1)
    assign mem_done = mem_busy && ((USE_EXT_RAM && ((mem_region_r == 3'd1) || (mem_region_r == 3'd4) || (mem_region_r == 3'd6))) ? ext_ram_ack : 1'b1);

    always_ff @(posedge clk_sys) begin
        if (cpu_reset) begin
            mem_busy     <= 1'b0;
            mem_owner_r  <= MEM_OWNER_NONE;
            mem_region_r <= 3'd0;
        end else if (mem_done) begin
            mem_busy    <= 1'b0;
            mem_owner_r <= MEM_OWNER_NONE;
        end else if (mem_access) begin
            mem_busy    <= 1'b1;
            mem_owner_r <= mem_grant_comb;
            if (sel_ram)
                mem_region_r <= 3'd1;
            else if (sel_vram)
                mem_region_r <= 3'd2;
            else if (sel_rom)
                mem_region_r <= 3'd3;
            else if (sel_cart1)
                mem_region_r <= (!USE_EXT_RAM || sel_cart1_ext_op) ? 3'd4 : 3'd0;
            else if (sel_cart1_nv)
                mem_region_r <= 3'd5;
            else if (sel_cart2)
                mem_region_r <= (!USE_EXT_RAM || sel_cart2_ext_op) ? 3'd6 : 3'd0;
            else if (sel_cart2_nv)
                mem_region_r <= 3'd7;
            else
                mem_region_r <= 3'd0;
        end
    end

    always_comb begin
        case (mem_region_r)
            3'd1:    mem_rdata = {ram_q_hi,      ram_q_lo};
            3'd2:    mem_rdata = {vram_q_hi,     vram_q_lo};
            3'd3:    mem_rdata = {rom_q_hi,      rom_q_lo};
            3'd4:    mem_rdata = {cart1_q_hi,    cart1_q_lo};
            3'd5:    mem_rdata = {cart1_nv_q_hi, cart1_nv_q_lo};
            3'd6:    mem_rdata = {cart2_q_hi,    cart2_q_lo};
            3'd7:    mem_rdata = {cart2_nv_q_hi, cart2_nv_q_lo};
            default: mem_rdata = 16'hFFFF;
        endcase
    end

    // -------------------------------------------------------------------------
    // Unified External I/O Bus Arbiter (DMA > CPU) + Peripheral Decode
    // -------------------------------------------------------------------------
    logic dma_io_req;
    assign dma_io_req = dma_req && dma_is_io;

    logic        io_busy;
    logic        io_owner_dma; // 1 = DMA, 0 = CPU
    logic        io_is_vdp_r;
    logic        io_is_gcp_r;
    logic        io_grant_dma;
    logic        io_start;
    logic [15:1] io_bus_addr;
    logic        io_bus_wr_en;
    logic [1:0]  io_bus_bytesel;
    logic [15:0] io_bus_wdata;

    assign io_grant_dma   = !io_busy && dma_io_req;
    assign io_start       = !io_busy && (dma_io_req || (cpu_io_access && !dma_unsync_active));
    assign io_bus_addr    = io_grant_dma ? dma_addr[15:1] : data_m_addr[15:1];
    assign io_bus_wr_en   = io_grant_dma ? dma_wr_en      : data_m_wr_en;
    assign io_bus_bytesel = io_grant_dma ? dma_bytesel    : data_m_bytesel;
    assign io_bus_wdata   = io_grant_dma ? dma_wdata      : data_m_data_out;

    // Decode Mindset I/O Peripherals:
    //   0x0000 - 0x7FFF : IBM PC Hardware I/O Trap (CPU accesses only)
    //   0x8040 - 0x8041 : Trap DMA1 FIFO Read
    //   0x8044 - 0x8045 : Trap Enable (W)
    //   0x8048 - 0x8049 : Trap Interrupt Clear (R)
    //   0x804C - 0x804D : Trap Disable (R)
    //   0x8050          : FDC Control (W)
    //   0x8054          : FDC DMA Data (RW)
    //   0x8058 - 0x8059 : FDC DMA Terminal Count (W, 16-bit)
    //   0x805C - 0x805D : FDC Interrupt Clear (R)
    //   0x8060          : i8272A Main Status Register (R)
    //   0x8062          : i8272A Command/Data/Result FIFO (RW)
    //   0x8080 - 0x80BF : Slot 0 Stereo Sound Module (ID 0x13 or i8042)
    //   0x80C0 - 0x80FF : Slot 1 RS-232 Serial Module (ID 0x73/0xF3 or INS8250)
    //   0x8100 - 0x813F : Slot 2 SASI Hard Disk Module (ID 0xEF or Xebec S1410)
    //   0x8180 - 0x81BF : Slot 4 CompactFlash Module (ID 0x9D or XT-CF registers)
    //   0x8200          : Mindset II display 64 KB half (W, bit 0: 1 = 0xB0000, 0 = 0xA0000; reads 0)
    //   0x8280 - 0x8283 : System MCU i8042 (umask16 0x00FF, a0 = addr[1])
    //   0x82A0 - 0x82A3 : On-board Sound MCU i8042 (umask16 0x00FF, a0 = addr[1])
    //   0x8300 - 0x8301 : GCP Blitter
    //   0x8320 - 0x8323 : VDP
    logic trap_win_sel;
    logic trap_dma_sel;
    logic trap_en_sel;
    logic trap_clr_sel;
    logic trap_dis_sel;
    logic fdc_ctrl_sel;
    logic fdc_dma_sel;
    logic fdc_dma_cnt_sel;
    logic fdc_irq_clr_sel;
    logic fdc_msr_sel;
    logic fdc_fifo_sel;
    logic slot0_io_sel;
    logic slot1_io_sel;
    logic slot2_io_sel;
    logic slot4_io_sel;
    logic disp_64k_sel;
    logic syscpu_io_sel;
    logic sndcpu_io_sel;
    logic vdp_io_sel;
    logic gcp_io_sel;
    logic gcp_irst_sel;

    assign trap_win_sel    = (io_bus_addr[15] == 1'b0) && !io_grant_dma;
    assign trap_dma_sel    = (io_bus_addr[15:1] == 15'h4020);
    assign trap_en_sel     = (io_bus_addr[15:1] == 15'h4022);
    assign trap_clr_sel    = (io_bus_addr[15:1] == 15'h4024);
    assign trap_dis_sel    = (io_bus_addr[15:1] == 15'h4026);
    assign fdc_ctrl_sel    = (io_bus_addr[15:1] == 15'h4028);
    assign fdc_dma_sel     = (io_bus_addr[15:1] == 15'h402A);
    assign fdc_dma_cnt_sel = (io_bus_addr[15:1] == 15'h402C);
    assign fdc_irq_clr_sel = (io_bus_addr[15:1] == 15'h402E);
    assign fdc_msr_sel     = (io_bus_addr[15:1] == 15'h4030);
    assign fdc_fifo_sel    = (io_bus_addr[15:1] == 15'h4031);
    assign slot0_io_sel    = (io_bus_addr[15:6] == 10'b1000_0000_10);
    assign slot1_io_sel    = (io_bus_addr[15:6] == 10'b1000_0000_11);
    assign slot2_io_sel    = (io_bus_addr[15:6] == 10'b1000_0001_00);
    assign slot4_io_sel    = (io_bus_addr[15:6] == 10'b1000_0001_10);
    assign disp_64k_sel    = (io_bus_addr[15:1] == 15'h4100);
    assign syscpu_io_sel   = (io_bus_addr[15:2] == 14'b1000_0010_1000_00);
    assign sndcpu_io_sel   = (io_bus_addr[15:2] == 14'b1000_0010_1010_00);
    assign vdp_io_sel      = (io_bus_addr[15:2] == 14'b1000_0011_0010_00);
    assign gcp_io_sel      = (io_bus_addr[15:1] == 15'h4180);
    assign gcp_irst_sel    = (io_bus_addr[15:5] == 11'b1000_0011_010);

    // Single-cycle I/O slave strobes
    logic        trap_access_stb, trap_dma_rd_stb, trap_en_stb, trap_clr_stb, trap_dis_stb;
    logic [15:0] trap_dma_rdata;

    logic        fdc_ctrl_wr_stb, fdc_dma_rd_stb, fdc_dma_wr_stb;
    logic        fdc_dma_cnt_wr_stb, fdc_irq_clr_stb;
    logic        fdc_fifo_rd_stb, fdc_fifo_wr_stb;
    logic [7:0]  fdc_msr_rdata, fdc_fifo_rdata, fdc_dma_rdata;

    logic        rs232_host_rd, rs232_host_wr;
    logic [7:0]  rs232_host_rdata;

    logic        sasi_host_rd, sasi_host_wr;
    logic [7:0]  sasi_host_rdata;

    logic        cf_host_rd, cf_host_wr;
    logic [7:0]  cf_host_rdata;

    logic        syscpu_host_rd, syscpu_host_wr;
    logic        snd_ob_rd,      snd_ob_wr;
    logic        snd_slot0_rd,   snd_slot0_wr;
    logic [7:0]  syscpu_host_rdata;
    logic [7:0]  snd_ob_rdata;
    logic [7:0]  snd_slot0_rdata;
    logic        gcp_irq_clr_stb;

    assign trap_access_stb    = io_start && trap_win_sel;
    assign trap_dma_rd_stb    = io_start && trap_dma_sel    && !io_bus_wr_en;
    assign trap_en_stb        = io_start && trap_en_sel     &&  io_bus_wr_en;
    assign trap_clr_stb       = io_start && trap_clr_sel    && !io_bus_wr_en;
    assign trap_dis_stb       = io_start && trap_dis_sel    && !io_bus_wr_en;

    assign fdc_ctrl_wr_stb    = io_start && fdc_ctrl_sel    &&  io_bus_wr_en && io_bus_bytesel[0];
    assign fdc_dma_rd_stb     = io_start && fdc_dma_sel     && !io_bus_wr_en && io_bus_bytesel[0];
    assign fdc_dma_wr_stb     = io_start && fdc_dma_sel     &&  io_bus_wr_en && io_bus_bytesel[0];
    assign fdc_dma_cnt_wr_stb = io_start && fdc_dma_cnt_sel &&  io_bus_wr_en;
    assign fdc_irq_clr_stb    = io_start && fdc_irq_clr_sel && !io_bus_wr_en;
    assign fdc_fifo_rd_stb    = io_start && fdc_fifo_sel    && !io_bus_wr_en && io_bus_bytesel[0];
    assign fdc_fifo_wr_stb    = io_start && fdc_fifo_sel    &&  io_bus_wr_en && io_bus_bytesel[0];

    assign rs232_host_rd  = io_start && slot1_io_sel  && !io_bus_wr_en && io_bus_bytesel[0];
    assign rs232_host_wr  = io_start && slot1_io_sel  &&  io_bus_wr_en && io_bus_bytesel[0];

    assign sasi_host_rd   = io_start && slot2_io_sel  && !io_bus_wr_en && io_bus_bytesel[0];
    assign sasi_host_wr   = io_start && slot2_io_sel  &&  io_bus_wr_en && io_bus_bytesel[0];

    assign cf_host_rd     = io_start && slot4_io_sel  && !io_bus_wr_en && io_bus_bytesel[0];
    assign cf_host_wr     = io_start && slot4_io_sel  &&  io_bus_wr_en && io_bus_bytesel[0];

    assign syscpu_host_rd = io_start && syscpu_io_sel && !io_bus_wr_en && io_bus_bytesel[0];
    assign syscpu_host_wr = io_start && syscpu_io_sel &&  io_bus_wr_en && io_bus_bytesel[0];
    assign snd_ob_rd      = io_start && sndcpu_io_sel && !io_bus_wr_en && io_bus_bytesel[0];
    assign snd_ob_wr      = io_start && sndcpu_io_sel &&  io_bus_wr_en && io_bus_bytesel[0];
    assign snd_slot0_rd   = io_start && slot0_io_sel  && !io_bus_wr_en && io_bus_bytesel[0];
    assign snd_slot0_wr   = io_start && slot0_io_sel  &&  io_bus_wr_en && io_bus_bytesel[0];
    assign gcp_irq_clr_stb = io_start && gcp_irst_sel && io_bus_wr_en;

    // Mindset II port 0x8200: 64 KB half of the 128 KB VRAM that the display reads (no effect with 32 KB)
    logic        disp_64k_hi;
    always_ff @(posedge clk_sys) begin
        if (cpu_reset)
            disp_64k_hi <= 1'b1;
        else if (io_start && disp_64k_sel && io_bus_wr_en && io_bus_bytesel[0])
            disp_64k_hi <= io_bus_wdata[0];
    end

    logic        vdp_io_access;
    logic        vdp_io_wr_en;
    logic        vdp_io_addr_ctrl;
    logic [1:0]  vdp_io_bytesel;
    logic [15:0] vdp_io_wdata;
    logic [15:0] vdp_io_rdata;
    logic        vdp_io_ack;

    logic        gcp_io_access;
    logic        gcp_io_wr_en;
    logic [15:0] gcp_io_rdata;
    logic        gcp_io_ack;

    // Latch request parameters when multi-cycle I/O slave is selected
    logic        io_wr_r;
    logic        io_addr_bit1_r;
    logic [1:0]  io_bytesel_r;
    logic [15:0] io_wdata_r;
    logic [15:0] io_fast_rdata_r;

    assign vdp_io_access    = (io_start && vdp_io_sel) || (io_busy && io_is_vdp_r);
    assign vdp_io_wr_en     = io_busy ? io_wr_r        : io_bus_wr_en;
    assign vdp_io_addr_ctrl = io_busy ? io_addr_bit1_r : io_bus_addr[1];
    assign vdp_io_bytesel   = io_busy ? io_bytesel_r   : io_bus_bytesel;
    assign vdp_io_wdata     = io_busy ? io_wdata_r     : io_bus_wdata;

    assign gcp_io_access    = (io_start && gcp_io_sel) || (io_busy && io_is_gcp_r);
    assign gcp_io_wr_en     = io_busy ? io_wr_r        : io_bus_wr_en;

    logic        io_default_ack;
    logic        io_done;
    logic [15:0] io_bus_rdata;

    assign io_default_ack = io_busy && !io_is_vdp_r && !io_is_gcp_r;
    assign io_done        = io_is_vdp_r ? vdp_io_ack :
                            io_is_gcp_r ? gcp_io_ack :
                                          io_default_ack;
    assign io_bus_rdata   = io_is_vdp_r ? vdp_io_rdata :
                            io_is_gcp_r ? gcp_io_rdata :
                                          io_fast_rdata_r;

    logic dma_io_ack;
    assign dma_io_ack   = io_done &&  io_owner_dma;
    assign cpu_io_ack   = io_done && !io_owner_dma;
    assign cpu_io_rdata = io_bus_rdata;

    // Combine Memory and I/O responses back to PCB DMA master
    assign dma_ack   = dma_is_io ? dma_io_ack   : dma_mem_ack;
    assign dma_rdata = dma_is_io ? io_bus_rdata : mem_rdata;

    always_ff @(posedge clk_sys) begin
        if (cpu_reset) begin
            io_busy          <= 1'b0;
            io_owner_dma     <= 1'b0;
            io_is_vdp_r      <= 1'b0;
            io_is_gcp_r      <= 1'b0;
            io_wr_r          <= 1'b0;
            io_addr_bit1_r   <= 1'b0;
            io_bytesel_r     <= 2'b11;
            io_wdata_r       <= 16'h0000;
            io_fast_rdata_r  <= 16'h0000;
            dbg_io_wr        <= 1'b0;
            dbg_io_rd        <= 1'b0;
            dbg_last_io_addr <= 16'h0000;
            dbg_last_io_data <= 16'h0000;
        end else begin
            dbg_io_wr <= 1'b0;
            dbg_io_rd <= 1'b0;

            if (io_busy) begin
                if (io_done) begin
                    io_busy     <= 1'b0;
                    io_is_vdp_r <= 1'b0;
                    io_is_gcp_r <= 1'b0;
                end
            end else if (io_start) begin
                io_busy        <= 1'b1;
                io_owner_dma   <= io_grant_dma;
                io_is_vdp_r    <= vdp_io_sel;
                io_is_gcp_r    <= gcp_io_sel;
                io_wr_r        <= io_bus_wr_en;
                io_addr_bit1_r <= io_bus_addr[1];
                io_bytesel_r   <= io_bus_bytesel;
                io_wdata_r     <= io_bus_wdata;

                // Latch single-cycle slave readback on io_start edge
                if (trap_dma_sel)
                    io_fast_rdata_r <= trap_dma_rdata;
                else if (fdc_dma_sel)
                    io_fast_rdata_r <= {8'h00, fdc_dma_rdata};
                else if (fdc_msr_sel)
                    io_fast_rdata_r <= {8'h00, fdc_msr_rdata};
                else if (fdc_fifo_sel)
                    io_fast_rdata_r <= {8'h00, fdc_fifo_rdata};
                else if (syscpu_io_sel)
                    io_fast_rdata_r <= {8'h00, syscpu_host_rdata};
                else if (sndcpu_io_sel)
                    io_fast_rdata_r <= {8'h00, snd_ob_rdata};
                else if (slot0_io_sel)
                    io_fast_rdata_r <= {8'h00, snd_slot0_rdata};
                else if (slot1_io_sel)
                    io_fast_rdata_r <= {8'h00, rs232_host_rdata};
                else if (slot2_io_sel)
                    io_fast_rdata_r <= {8'h00, sasi_host_rdata};
                else if (slot4_io_sel)
                    io_fast_rdata_r <= {8'h00, cf_host_rdata};
                else
                    io_fast_rdata_r <= 16'h0000;

                dbg_last_io_addr <= {io_bus_addr, (io_bus_bytesel == 2'b10)};
                if (io_bus_wr_en) begin
                    dbg_io_wr        <= 1'b1;
                    dbg_last_io_data <= io_bus_wdata;
                end else begin
                    dbg_io_rd        <= 1'b1;
                end
            end

            // Also expose 80186 PCB register accesses (0xFF00..0xFFFF) on dbg_io_*
            if (!io_start && pcb_ack) begin
                dbg_last_io_addr <= {data_m_addr[15:1], (data_m_bytesel == 2'b10)};
                if (data_m_wr_en) begin
                    dbg_io_wr        <= 1'b1;
                    dbg_last_io_data <= data_m_data_out;
                end else begin
                    dbg_io_rd        <= 1'b1;
                    dbg_last_io_data <= pcb_rdata;
                end
            end
        end
    end

    // Debug observation outputs
    assign dbg_bus_addr   = {mem_addr, 1'b0};
    assign dbg_bus_data   = mem_wdata;
    assign dbg_mem_wr     = mem_access && mem_wr_en;
`ifdef VERILATOR
    logic cpu_has_fetched;
    always_ff @(posedge clk_sys) begin
        if (cpu_reset)
            cpu_has_fetched <= 1'b0;
        else if (cpu.Microcode.fifo_rd_en)
            cpu_has_fetched <= 1'b1;
    end
    assign dbg_cpu_halted = cpu_has_fetched && cpu.is_hlt;
`else
    assign dbg_cpu_halted = 1'b0;
`endif

    // -------------------------------------------------------------------------
    // Mindset Graphics Co-Processor (GCP Blitter, 0x8300 - 0x8301, 0x8340 IRST)
    // -------------------------------------------------------------------------
    mindset_gcp gcp (
        .clk         (clk_sys),
        .reset       (cpu_reset),
        .io_access   (gcp_io_access),
        .io_wr_en    (gcp_io_wr_en),
        .io_rdata    (gcp_io_rdata),
        .io_ack      (gcp_io_ack),
        .irq_clr     (gcp_irq_clr_stb),
        .gcp_irq     (gcp_irq),
        .mem_req     (gcp_mem_req),
        .mem_addr    (gcp_mem_addr),
        .mem_wr_en   (gcp_mem_wr_en),
        .mem_bytesel (gcp_mem_bytesel),
        .mem_wdata   (gcp_mem_wdata),
        .mem_rdata   (mem_rdata),
        .mem_ack     (gcp_mem_ack),
        .busy        (gcp_busy)
    );

    // -------------------------------------------------------------------------
    // Mindset Video Display Processor (VDP, 0x8320 - 0x8323)
    // -------------------------------------------------------------------------
    assign ce_pix = ce_vdp_2x;

    mindset_vdp vdp (
        .clk          (clk_sys),
        .reset        (cpu_reset),
        .ce_vdp       (ce_vdp_2x),
        .io_access    (vdp_io_access),
        .io_wr_en     (vdp_io_wr_en),
        .io_addr_ctrl (vdp_io_addr_ctrl),
        .io_bytesel   (vdp_io_bytesel),
        .io_wdata     (vdp_io_wdata),
        .io_rdata     (vdp_io_rdata),
        .io_ack       (vdp_io_ack),
        .vram_addr    (vdp_vram_addr),
        .vram_bank_hi (vdp_vram_bank_hi),
        .disp_64k_hi  (disp_64k_hi),
        .vram_64k_hi  (vdp_vram_64k_hi),
        .vram_rdata   (vdp_vram_data),
        .irq_vblank   (vdp_irq_vblank),
        .irq_scanline (vdp_irq_scanline),
        .vga_r        (vga_r),
        .vga_g        (vga_g),
        .vga_b        (vga_b),
        .vga_hs       (vga_hs),
        .vga_vs       (vga_vs),
        .vga_hblank   (vga_hblank),
        .vga_vblank   (vga_vblank),
        .vga_de       (vga_de),
        .dbg_screen_dx(dbg_vdp_dx)
    );

    // -------------------------------------------------------------------------
    // Keyboard / Mouse / Joystick MCU (Intel i8749 @ 6.000 MHz)
    // -------------------------------------------------------------------------
    logic kbd_tx;

    mindset_kbd kbd (
        .clk             (clk_sys),
        .reset           (cpu_reset),
        .ce_6m           (ce_6m),
        .rom_wr          (kbdcpu_rom_wr),
        .rom_addr        (ioctl_addr[10:0]),
        .rom_wdata       (ioctl_dout),
        .ps2_key         (ps2_key),
        .ps2_mouse       (ps2_mouse),
        .joystick_0      (joystick_0),
        .mouse_port_a    (mouse_port_a),
        .kbd_tx          (kbd_tx),
        .dbg_kbd_backlog (dbg_kbd_backlog)
    );

    // -------------------------------------------------------------------------
    // System MCU Battery-Backed NVRAM (32 bytes: RAM[0x20-0x3F]) + RTC Sync
    //   On cold reset, syscpu ROM (0x048-0x05F) wipes RAM[0x20-0x3F] to 0x01
    //   before jumping to 0x100. When sys_nvram_en=1, we restore the 32-byte
    //   battery-backed NVRAM + decoded MiSTer/host BCD RTC at PC==0x100, then
    //   continuously mirror RAM[0x20-0x3F] back into sys_nvram so changes made
    //   in Mindset System Configuration (F11) survive soft resets and can be
    //   saved to disk.
    // -------------------------------------------------------------------------
    typedef enum logic [1:0] {
        NV_WAIT     = 2'd0,
        NV_RESTORE  = 2'd1,
        NV_ACTIVE   = 2'd2,
        NV_RTC_SYNC = 2'd3
    } nv_state_t;

    function automatic logic [7:0] bcd2bin(input logic [7:0] b);
        return {3'd0, b[7:4], 1'b0} + {1'd0, b[7:4], 3'b0} + {4'd0, b[3:0]};
    endfunction

    logic [7:0] sys_nvram [0:31];
    logic       sys_nvram_custom;
    nv_state_t  nv_state;
    logic [4:0] nvram_idx;
    logic       rtc_toggle_r;

    logic       rtc_valid;
    logic [7:0] rtc_sec_bin, rtc_min_bin, rtc_hr_bin;
    logic [7:0] rtc_day_bin, rtc_mon_bin, rtc_yr_bin, rtc_dow_bin;

    assign rtc_valid   = (rtc[39:32] != 8'd0) && (rtc[31:24] != 8'd0);
    assign rtc_sec_bin = bcd2bin(rtc[7:0]);
    assign rtc_min_bin = bcd2bin(rtc[15:8]);
    assign rtc_hr_bin  = bcd2bin(rtc[23:16]);
    assign rtc_day_bin = bcd2bin(rtc[31:24]);
    assign rtc_mon_bin = bcd2bin(rtc[39:32]);
    assign rtc_yr_bin  = bcd2bin(rtc[47:40]);
    assign rtc_dow_bin = bcd2bin(rtc[55:48]) + 8'd1;

    logic [7:0] nvram_default_byte;
    always_comb begin
        case (nvram_idx)
            5'h02:   nvram_default_byte = 8'd0;   // Seconds (00)
            5'h03:   nvram_default_byte = 8'd0;   // Minutes (00)
            5'h04:   nvram_default_byte = 8'd12;  // Hours (12)
            5'h05:   nvram_default_byte = 8'd1;   // Day of week (1=Sun)
            5'h06:   nvram_default_byte = 8'd1;   // Day of month (01)
            5'h07:   nvram_default_byte = 8'd4;   // Month (04 = April)
            5'h08:   nvram_default_byte = 8'd84;  // Year (1984)
            5'h1D:   nvram_default_byte = 8'h34;  // Config: Valid=1, TV=1, Beep=0, Cart1/Cart2/Disk
            5'h1E:   nvram_default_byte = 8'h77;  // Screen position: centered in 752x480 raster
            default: nvram_default_byte = 8'h00;
        endcase
    end

    logic [7:0] nvram_rtc_byte;
    logic       nvram_is_rtc_idx;
    always_comb begin
        nvram_is_rtc_idx = 1'b1;
        case (nvram_idx)
            5'h02:   nvram_rtc_byte = rtc_sec_bin;
            5'h03:   nvram_rtc_byte = rtc_min_bin;
            5'h04:   nvram_rtc_byte = rtc_hr_bin;
            5'h05:   nvram_rtc_byte = rtc_dow_bin;
            5'h06:   nvram_rtc_byte = rtc_day_bin;
            5'h07:   nvram_rtc_byte = rtc_mon_bin;
            5'h08:   nvram_rtc_byte = rtc_yr_bin;
            default: begin
                nvram_rtc_byte   = 8'h00;
                nvram_is_rtc_idx = 1'b0;
            end
        endcase
    end

    logic [7:0] nvram_restore_byte;
    always_comb begin
        if (rtc_valid && nvram_is_rtc_idx)
            nvram_restore_byte = nvram_rtc_byte;
        else if (sys_nvram_custom)
            nvram_restore_byte = sys_nvram[nvram_idx];
        else
            nvram_restore_byte = nvram_default_byte;
    end

    logic       syscpu_ext_ram_wr;
    logic [6:0] syscpu_ext_ram_addr;
    logic [7:0] syscpu_ext_ram_wdata;
    logic [6:0] syscpu_ext_ram_raddr;
    logic [7:0] syscpu_ext_ram_rdata;

    assign syscpu_ext_ram_wr    = !cpu_reset && ((nv_state == NV_RESTORE) || (nv_state == NV_RTC_SYNC));
    assign syscpu_ext_ram_addr  = {2'b01, nvram_idx}; // RAM[0x20..0x3F]
    assign syscpu_ext_ram_wdata = (nv_state == NV_RTC_SYNC) ? nvram_rtc_byte : nvram_restore_byte;
    assign syscpu_ext_ram_raddr = {2'b01, nvram_idx};
    assign sys_nvram_rdata      = sys_nvram[sys_nvram_raddr];

    // -------------------------------------------------------------------------
    // System MCU (Intel i8042 @ 7.159091 MHz, I/O 0x8280 - 0x8283)
    //   T0 = kbd_tx, T1 = ~fdc_int (1 until Phase 6)
    //   P2[0] = ~yellow_led, P2[1] = ~green_led, P2[2] = ~red_led
    //   P2[6] = ~module_id_mode, P2[7] = ~INT3
    // -------------------------------------------------------------------------
    /* verilator lint_off UNUSEDSIGNAL */
    logic [7:0]  sys_p1_out, sys_p2_out, sys_bus_out;
    logic        sys_p1_wr, sys_p2_wr, sys_bus_rd;
    logic [11:0] sys_dbg_pc;
    logic [7:0]  sys_dbg_a, sys_dbg_r6, sys_dbg_r7;
    /* verilator lint_on UNUSEDSIGNAL */

    logic sys_bk_wr;
    assign sys_bk_wr = bk_nv_wr && (bk_nv_sel == 2'd0);

    always_ff @(posedge clk_sys) begin
        nv_dirty_pulse <= 1'b0;
        if (mem_access && (sel_cart1_nv || sel_cart2_nv) && mem_wr_en)
            nv_dirty_pulse <= 1'b1;

        if (sys_nvram_dl_wr) begin
            sys_nvram[ioctl_addr[4:0]] <= ioctl_dout;
            sys_nvram_custom <= 1'b1;
        end else if (sys_bk_wr) begin
            sys_nvram[bk_nv_addr[4:0]] <= bk_nv_wdata;
            sys_nvram_custom <= 1'b1;
        end

        if (cpu_reset) begin
            nv_state     <= NV_WAIT;
            nvram_idx    <= 5'd0;
            rtc_toggle_r <= rtc[64];
        end else begin
            case (nv_state)
                NV_WAIT: begin
                    if (sys_nvram_en && (sys_dbg_pc == 12'h100)) begin
                        nv_state     <= NV_RESTORE;
                        nvram_idx    <= 5'd0;
                        rtc_toggle_r <= rtc[64];
                    end
                end
                NV_RESTORE: begin
                    if (!sys_nvram_dl_wr && !sys_bk_wr)
                        sys_nvram[nvram_idx] <= nvram_restore_byte;
                    if (nvram_idx == 5'd31) begin
                        if (!sys_nvram_dl_wr && !sys_bk_wr)
                            sys_nvram_custom <= 1'b1;
                        nv_state  <= NV_ACTIVE;
                        nvram_idx <= 5'd0;
                    end else begin
                        nvram_idx <= nvram_idx + 5'd1;
                    end
                end
                NV_ACTIVE: begin
                    if (!sys_nvram_dl_wr && !sys_bk_wr) begin
                        if ((nvram_idx >= 5'd9) && (syscpu_ext_ram_rdata != sys_nvram[nvram_idx]))
                            nv_dirty_pulse <= 1'b1;
                        sys_nvram[nvram_idx] <= syscpu_ext_ram_rdata;
                    end
                    if (sys_nvram_en && rtc_valid && (rtc[64] != rtc_toggle_r)) begin
                        rtc_toggle_r <= rtc[64];
                        nvram_idx    <= 5'd2;
                        nv_state     <= NV_RTC_SYNC;
                    end else begin
                        nvram_idx <= nvram_idx + 5'd1;
                    end
                end
                NV_RTC_SYNC: begin
                    if (!sys_nvram_dl_wr && !sys_bk_wr)
                        sys_nvram[nvram_idx] <= nvram_rtc_byte;
                    if (nvram_idx == 5'd8) begin
                        nv_state  <= NV_ACTIVE;
                        nvram_idx <= 5'd0;
                    end else begin
                        nvram_idx <= nvram_idx + 5'd1;
                    end
                end
            endcase
        end
    end

    mcs48_upi41 #(
        .IS_UPI41(1)
    ) syscpu (
        .clk           (clk_sys),
        .reset         (cpu_reset),
        .ce            (ce_syscpu),
        .rom_wr        (syscpu_rom_wr),
        .rom_addr      (ioctl_addr[10:0]),
        .rom_wdata     (ioctl_dout),
        .p1_in         ({~gcp_irq, 7'b111_1111}),
        .p1_out        (sys_p1_out),
        .p1_wr_pulse   (sys_p1_wr),
        .p2_in         (8'hFF),
        .p2_out        (sys_p2_out),
        .p2_wr_pulse   (sys_p2_wr),
        .bus_in        (8'hFF),
        .bus_out       (sys_bus_out),
        .bus_rd_pulse  (sys_bus_rd),
        .t0_in         (kbd_tx),
        .t1_in         (~fdc_int),
        .irq_in        (1'b0),
        .host_rd       (syscpu_host_rd),
        .host_wr       (syscpu_host_wr),
        .host_a0       (io_bus_addr[1]),
        .host_wdata    (io_bus_wdata[7:0]),
        .host_rdata    (syscpu_host_rdata),
        .ext_ram_wr    (syscpu_ext_ram_wr),
        .ext_ram_addr  (syscpu_ext_ram_addr),
        .ext_ram_wdata (syscpu_ext_ram_wdata),
        .ext_ram_raddr (syscpu_ext_ram_raddr),
        .ext_ram_rdata (syscpu_ext_ram_rdata),
        .dbg_pc        (sys_dbg_pc),
        .dbg_a         (sys_dbg_a),
        .dbg_r6        (sys_dbg_r6),
        .dbg_r7        (sys_dbg_r7)
    );

    logic module_id_mode;
    assign led_yellow     = ~sys_p2_out[0];
    assign led_green      = ~sys_p2_out[1];
    assign led_red        = ~sys_p2_out[2];
    assign module_id_mode = ~sys_p2_out[6];
    assign syscpu_int3    = ~sys_p2_out[7];

    // -------------------------------------------------------------------------
    // Sound Subsystem: On-board i8042 (0x82A0-0x82A3) + Stereo Slot 0 (0x8080-0x80BF)
    // -------------------------------------------------------------------------
    mindset_sound sound (
        .clk            (clk_sys),
        .reset          (cpu_reset),
        .ce_12m         (ce_12m),
        .stereo_en      (stereo_en),
        .module_id_mode (module_id_mode),
        .beeper_on      (~sys_p2_out[5]),
        .beeper_hz      (beeper_hz),
        .rom_wr         (sndcpu_rom_wr),
        .rom_addr       (ioctl_addr[10:0]),
        .rom_wdata      (ioctl_dout),
        .onboard_rd     (snd_ob_rd),
        .onboard_wr     (snd_ob_wr),
        .onboard_a0     (io_bus_addr[1]),
        .onboard_wdata  (io_bus_wdata[7:0]),
        .onboard_rdata  (snd_ob_rdata),
        .slot0_rd       (snd_slot0_rd),
        .slot0_wr       (snd_slot0_wr),
        .slot0_a0       (io_bus_addr[1]),
        .slot0_wdata    (io_bus_wdata[7:0]),
        .slot0_rdata    (snd_slot0_rdata),
        .audio_l        (audio_l),
        .audio_r        (audio_r)
    );

    // -------------------------------------------------------------------------
    // IBM PC Hardware I/O Trap (0x0000-0x7FFF, 0x8040 DMA1, 0x8044/8048/804C)
    // -------------------------------------------------------------------------
    mindset_iotrap iotrap (
        .clk          (clk_sys),
        .reset        (cpu_reset),
        .trap_access  (trap_access_stb),
        .trap_wr_en   (io_bus_wr_en),
        .trap_addr    ({io_bus_addr[14:1], (io_bus_bytesel == 2'b10)}),
        .trap_wdata   (io_bus_wdata),
        .dma_rd       (trap_dma_rd_stb),
        .dma_rdata    (trap_dma_rdata),
        .trap_enable  (trap_en_stb),
        .irq_clr      (trap_clr_stb),
        .trap_disable (trap_dis_stb),
        .trap_drq     (trap_drq),
        .trap_int     (trap_int),
        .trap_nmi     (trap_nmi)
    );

    // -------------------------------------------------------------------------
    // Intel i8272A Floppy Disk Controller (0x8050 - 0x8062, Dual 360 KB Drives)
    // -------------------------------------------------------------------------
    logic [1:0] fdc_drive_led;

    i8272_fdc fdc (
        .clk          (clk_sys),
        .reset        (cpu_reset),
        .ctrl_wr      (fdc_ctrl_wr_stb),
        .dma_rd       (fdc_dma_rd_stb),
        .dma_wr       (fdc_dma_wr_stb),
        .dma_cnt_wr   (fdc_dma_cnt_wr_stb),
        .irq_clr      (fdc_irq_clr_stb),
        .fifo_rd      (fdc_fifo_rd_stb),
        .fifo_wr      (fdc_fifo_wr_stb),
        .host_wdata   (io_bus_wdata),
        .msr_rdata    (fdc_msr_rdata),
        .fifo_rdata   (fdc_fifo_rdata),
        .dma_rdata    (fdc_dma_rdata),
        .fdc_int      (fdc_int),
        .fdc_drq      (fdc_drq),
        .drive_led    (fdc_drive_led),
        .img_mounted  (img_mounted[1:0]),
        .img_readonly (img_readonly),
        .img_size     (img_size),
        .sd_lba0      (sd_lba0),
        .sd_lba1      (sd_lba1),
        .sd_rd        (sd_rd[1:0]),
        .sd_wr        (sd_wr[1:0]),
        .sd_ack       (sd_ack[1:0]),
        .sd_buff_addr (sd_buff_addr),
        .sd_buff_dout (sd_buff_dout),
        .sd_buff_din0 (sd_buff_din0),
        .sd_buff_din1 (sd_buff_din1),
        .sd_buff_wr   (sd_buff_wr)
    );

    assign led_fdd0 = fdc_drive_led[0];
    assign led_fdd1 = fdc_drive_led[1];

    // -------------------------------------------------------------------------
    // Optional Slot 1 RS-232 Serial Module (INS8250, 0x80C0 - 0x80FF, ID 0x73)
    // -------------------------------------------------------------------------
    mindset_rs232 rs232 (
        .clk            (clk_sys),
        .reset          (cpu_reset),
        .ce_6m          (ce_6m),
        .rs232_en       (rs232_en),
        .module_id_mode (module_id_mode),
        .host_rd        (rs232_host_rd),
        .host_wr        (rs232_host_wr),
        .reg_addr       (io_bus_addr[3:1]),
        .host_wdata     (io_bus_wdata[7:0]),
        .host_rdata     (rs232_host_rdata),
        .uart_rxd       (uart_rxd),
        .uart_txd       (uart_txd),
        .uart_cts       (uart_cts),
        .uart_rts       (uart_rts),
        .uart_dsr       (uart_dsr),
        .uart_dtr       (uart_dtr),
        .uart_irq       (rs232_uart_irq)
    );

    // -------------------------------------------------------------------------
    // Optional Slot 2 SASI Hard Disk Module (Xebec S1410, 0x8100 - 0x813F, ID 0xEF)
    // -------------------------------------------------------------------------
    mindset_sasi_hd sasi_hd (
        .clk            (clk_sys),
        .reset          (cpu_reset),
        .sasi_en        (sasi_en),
        .module_id_mode (module_id_mode),
        .host_rd        (sasi_host_rd),
        .host_wr        (sasi_host_wr),
        .reg_sel        (io_bus_addr[5:4]),
        .host_wdata     (io_bus_wdata[7:0]),
        .host_rdata     (sasi_host_rdata),
        .img_mounted    (img_mounted[2]),
        .img_readonly   (img_readonly),
        .img_size       (img_size),
        .sd_lba         (sd_lba2),
        .sd_rd          (sd_rd[2]),
        .sd_wr          (sd_wr[2]),
        .sd_ack         (sd_ack[2]),
        .sd_buff_addr   (sd_buff_addr),
        .sd_buff_dout   (sd_buff_dout),
        .sd_buff_din    (sd_buff_din2),
        .sd_buff_wr     (sd_buff_wr),
        .led_hd         (led_hd)
    );

    // -------------------------------------------------------------------------
    // Optional Slot 4 CompactFlash Module (XT-CF registers, 0x8180 - 0x81BF, ID 0x9D)
    // -------------------------------------------------------------------------
    mindset_cf cf (
        .clk            (clk_sys),
        .reset          (cpu_reset),
        .cf_en          (cf_en),
        .module_id_mode (module_id_mode),
        .host_rd        (cf_host_rd),
        .host_wr        (cf_host_wr),
        .reg_addr       (io_bus_addr[5:1]),
        .host_wdata     (io_bus_wdata[7:0]),
        .host_rdata     (cf_host_rdata),
        .img_mounted    (cf_img_mounted),
        .img_readonly   (img_readonly),
        .img_size       (img_size),
        .sd_lba         (cf_sd_lba),
        .sd_rd          (cf_sd_rd),
        .sd_wr          (cf_sd_wr),
        .sd_ack         (cf_sd_ack),
        .sd_buff_addr   (sd_buff_addr),
        .sd_buff_dout   (sd_buff_dout),
        .sd_buff_din    (cf_sd_buff_din),
        .sd_buff_wr     (sd_buff_wr),
        .led_cf         (led_cf)
    );

endmodule
