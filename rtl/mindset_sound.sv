//============================================================================
//  1984 Mindset Personal Computer - Sound Subsystem
//    - On-board Sound MCU: Intel i8042 (UPI-41A @ 12.000 MHz), I/O 0x82A0-0x82A3
//    - Optional Stereo Sound Module (Slot 0): Intel i8042 @ 12.000 MHz,
//        I/O 0x8080-0x80BF (returns ID 0x13 when module_id_mode == 1,
//        else mirrored i8042 DATA/STATUS at +0/+2)
//    - Dual R2R-style multiplying DACs:
//        P1 = 8-bit waveform (0x80 center), P2 = 8-bit volume (0x00..0xFF)
//        Signed 16-bit audio = s8(P1 - 0x80) * u8(P2)  [-32640 .. +32385]
//    - 4-pole analog reconstruction low-pass filter (375 kHz sample rate,
//        alpha = 1/32 -> ~1.86 kHz pole, -57 dB at the ~9.6 kHz 4-voice
//        time-division-multiplexed DAC switching carrier)
//============================================================================

`default_nettype none

module mindset_sound #(
    parameter bit LPF_EN = 1'b1
) (
    input  logic        clk,
    input  logic        reset,
    input  logic        ce_12m,

    // Enable optional Stereo Sound Module in Slot 0 (0x8080-0x80BF)
    input  logic        stereo_en,
    // 1 = Slot 0 returns module ID (0x13), 0 = active i8042 registers
    input  logic        module_id_mode,

    // Shared 2 KB Sound MCU ROM loader (253006-001.u16)
    input  logic        rom_wr,
    input  logic [10:0] rom_addr,
    input  logic [7:0]  rom_wdata,

    // On-board Sound MCU host interface (0x82A0-0x82A3, a0 = addr[1])
    input  logic        onboard_rd,
    input  logic        onboard_wr,
    input  logic        onboard_a0,
    input  logic [7:0]  onboard_wdata,
    output logic [7:0]  onboard_rdata,

    // Slot 0 Stereo Sound Module host interface (0x8080-0x80BF, a0 = addr[1])
    input  logic        slot0_rd,
    input  logic        slot0_wr,
    input  logic        slot0_a0,
    input  logic [7:0]  slot0_wdata,
    output logic [7:0]  slot0_rdata,

    // 16-bit signed stereo PCM audio output
    output logic [15:0] audio_l,
    output logic [15:0] audio_r
);

    // -------------------------------------------------------------------------
    // On-board Sound MCU (i8042 @ 12.000 MHz)
    // -------------------------------------------------------------------------
    /* verilator lint_off UNUSEDSIGNAL */
    logic [7:0]  ob_p1_out, ob_p2_out, ob_bus_out;
    logic        ob_p1_wr, ob_p2_wr, ob_bus_rd;
    logic [7:0]  ob_ext_ram_rdata;
    logic [11:0] ob_dbg_pc;
    logic [7:0]  ob_dbg_a;
    /* verilator lint_on UNUSEDSIGNAL */

    mcs48_upi41 #(
        .IS_UPI41(1)
    ) onboard_mcu (
        .clk          (clk),
        .reset        (reset),
        .ce           (ce_12m),
        .rom_wr       (rom_wr),
        .rom_addr     (rom_addr),
        .rom_wdata    (rom_wdata),
        .p1_in        (8'hFF),
        .p1_out       (ob_p1_out),
        .p1_wr_pulse  (ob_p1_wr),
        .p2_in        (8'hFF),
        .p2_out       (ob_p2_out),
        .p2_wr_pulse  (ob_p2_wr),
        .bus_in       (8'hFF),
        .bus_out      (ob_bus_out),
        .bus_rd_pulse (ob_bus_rd),
        .t0_in        (1'b0),
        .t1_in        (1'b0),
        .irq_in       (1'b0),
        .host_rd      (onboard_rd),
        .host_wr      (onboard_wr),
        .host_a0      (onboard_a0),
        .host_wdata   (onboard_wdata),
        .host_rdata   (onboard_rdata),
        .ext_ram_wr   (1'b0),
        .ext_ram_addr (7'd0),
        .ext_ram_wdata(8'd0),
        .ext_ram_raddr(7'd0),
        .ext_ram_rdata(ob_ext_ram_rdata),
        .dbg_pc       (ob_dbg_pc),
        .dbg_a        (ob_dbg_a)
    );

    // Latch waveform (P1, idle 0x80) and volume (P2, idle 0x00) on MCU port writes
    logic [7:0] ob_wave, ob_vol;
    always_ff @(posedge clk) begin
        if (reset) begin
            ob_wave <= 8'h80;
            ob_vol  <= 8'h00;
        end else begin
            if (ob_p1_wr) ob_wave <= ob_p1_out;
            if (ob_p2_wr) ob_vol  <= ob_p2_out;
        end
    end

    // -------------------------------------------------------------------------
    // Optional Stereo Sound Module MCU (Slot 0, i8042 @ 12.000 MHz)
    // -------------------------------------------------------------------------
    logic stereo_rd, stereo_wr;
    assign stereo_rd = stereo_en && !module_id_mode && slot0_rd;
    assign stereo_wr = stereo_en && !module_id_mode && slot0_wr;

    /* verilator lint_off UNUSEDSIGNAL */
    logic [7:0]  st_p1_out, st_p2_out, st_bus_out;
    logic        st_p1_wr, st_p2_wr, st_bus_rd;
    logic [7:0]  st_host_rdata;
    logic [7:0]  st_ext_ram_rdata;
    logic [11:0] st_dbg_pc;
    logic [7:0]  st_dbg_a;
    /* verilator lint_on UNUSEDSIGNAL */

    mcs48_upi41 #(
        .IS_UPI41(1)
    ) stereo_mcu (
        .clk          (clk),
        .reset        (reset || !stereo_en),
        .ce           (ce_12m),
        .rom_wr       (rom_wr),
        .rom_addr     (rom_addr),
        .rom_wdata    (rom_wdata),
        .p1_in        (8'hFF),
        .p1_out       (st_p1_out),
        .p1_wr_pulse  (st_p1_wr),
        .p2_in        (8'hFF),
        .p2_out       (st_p2_out),
        .p2_wr_pulse  (st_p2_wr),
        .bus_in       (8'hFF),
        .bus_out      (st_bus_out),
        .bus_rd_pulse (st_bus_rd),
        .t0_in        (1'b0),
        .t1_in        (1'b0),
        .irq_in       (1'b0),
        .host_rd      (stereo_rd),
        .host_wr      (stereo_wr),
        .host_a0      (slot0_a0),
        .host_wdata   (slot0_wdata),
        .host_rdata   (st_host_rdata),
        .ext_ram_wr   (1'b0),
        .ext_ram_addr (7'd0),
        .ext_ram_wdata(8'd0),
        .ext_ram_raddr(7'd0),
        .ext_ram_rdata(st_ext_ram_rdata),
        .dbg_pc       (st_dbg_pc),
        .dbg_a        (st_dbg_a)
    );

    logic [7:0] st_wave, st_vol;
    always_ff @(posedge clk) begin
        if (reset) begin
            st_wave <= 8'h80;
            st_vol  <= 8'h00;
        end else if (!stereo_en) begin
            st_wave <= 8'h80;
            st_vol  <= 8'h00;
        end else begin
            if (st_p1_wr) st_wave <= st_p1_out;
            if (st_p2_wr) st_vol  <= st_p2_out;
        end
    end

    // Slot 0 read mux: ID 0x13 in module_id_mode, active i8042 regs otherwise
    always_comb begin
        if (!stereo_en)
            slot0_rdata = 8'h00;
        else if (module_id_mode)
            slot0_rdata = 8'h13;
        else
            slot0_rdata = st_host_rdata;
    end

    // -------------------------------------------------------------------------
    // Signed 16-bit Multiplying DAC Output
    //   wave_s in [-128, +127], vol_s in [0, 255] -> product in [-32640, +32385]
    // -------------------------------------------------------------------------
    logic signed [7:0]  ob_wave_s, st_wave_s;
    logic signed [8:0]  ob_vol_s,  st_vol_s;
    /* verilator lint_off UNUSEDSIGNAL */
    logic signed [16:0] ob_prod,   st_prod;
    /* verilator lint_on UNUSEDSIGNAL */

    assign ob_wave_s = $signed(ob_wave - 8'h80);
    assign ob_vol_s  = $signed({1'b0, ob_vol});
    assign ob_prod   = ob_wave_s * ob_vol_s;

    assign st_wave_s = $signed(st_wave - 8'h80);
    assign st_vol_s  = $signed({1'b0, st_vol});
    assign st_prod   = st_wave_s * st_vol_s;

    // -------------------------------------------------------------------------
    // 4-Pole Analog Reconstruction Low-Pass Filter (Multiplier-Free)
    //   Sample tick: ce_12m / 32 = 375.0 kHz (well above 9.6 kHz TDM carrier)
    //   Each pole:   y <= y + ((x - y) >>> 5)  (alpha = 1/32 -> fc ~ 1865 Hz)
    //   4 cascaded poles suppress the ~9.6 kHz 4-voice TDM carrier by ~57 dB
    //   while keeping musical audio (50 Hz - 1.5 kHz) clean and warm.
    //   Fixed-point Q16.10 stored in 28-bit signed registers (2 guard bits).
    // -------------------------------------------------------------------------
    logic [4:0] lpf_div;
    logic       ce_lpf;
    always_ff @(posedge clk) begin
        if (reset)
            lpf_div <= 5'd0;
        else if (ce_12m)
            lpf_div <= lpf_div + 5'd1;
    end
    assign ce_lpf = ce_12m && (lpf_div == 5'd31);

    /* verilator lint_off UNUSEDSIGNAL */
    logic signed [27:0] ob_lpf0, ob_lpf1, ob_lpf2, ob_lpf3;
    logic signed [27:0] st_lpf0, st_lpf1, st_lpf2, st_lpf3;
    /* verilator lint_on UNUSEDSIGNAL */

    logic signed [27:0] ob_in_fp, st_in_fp;
    assign ob_in_fp = $signed({{2{ob_prod[15]}}, ob_prod[15:0], 10'd0});
    assign st_in_fp = $signed({{2{st_prod[15]}}, st_prod[15:0], 10'd0});

    always_ff @(posedge clk) begin
        if (reset) begin
            ob_lpf0 <= 28'sd0;
            ob_lpf1 <= 28'sd0;
            ob_lpf2 <= 28'sd0;
            ob_lpf3 <= 28'sd0;
            st_lpf0 <= 28'sd0;
            st_lpf1 <= 28'sd0;
            st_lpf2 <= 28'sd0;
            st_lpf3 <= 28'sd0;
            audio_l <= 16'h0000;
            audio_r <= 16'h0000;
        end else begin
            if (ce_lpf) begin
                ob_lpf0 <= ob_lpf0 + ((ob_in_fp - ob_lpf0) >>> 5);
                ob_lpf1 <= ob_lpf1 + ((ob_lpf0  - ob_lpf1) >>> 5);
                ob_lpf2 <= ob_lpf2 + ((ob_lpf1  - ob_lpf2) >>> 5);
                ob_lpf3 <= ob_lpf3 + ((ob_lpf2  - ob_lpf3) >>> 5);

                if (stereo_en) begin
                    st_lpf0 <= st_lpf0 + ((st_in_fp - st_lpf0) >>> 5);
                    st_lpf1 <= st_lpf1 + ((st_lpf0  - st_lpf1) >>> 5);
                    st_lpf2 <= st_lpf2 + ((st_lpf1  - st_lpf2) >>> 5);
                    st_lpf3 <= st_lpf3 + ((st_lpf2  - st_lpf3) >>> 5);
                end else begin
                    st_lpf0 <= 28'sd0;
                    st_lpf1 <= 28'sd0;
                    st_lpf2 <= 28'sd0;
                    st_lpf3 <= 28'sd0;
                end
            end

            if (LPF_EN) begin
                audio_l <= ob_lpf3[25:10];
                audio_r <= stereo_en ? st_lpf3[25:10] : ob_lpf3[25:10];
            end else begin
                audio_l <= ob_prod[15:0];
                audio_r <= stereo_en ? st_prod[15:0] : ob_prod[15:0];
            end
        end
    end

endmodule
