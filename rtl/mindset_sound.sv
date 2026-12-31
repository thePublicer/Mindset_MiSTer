//============================================================================
//  1984 Mindset Personal Computer - Sound Subsystem
//    - On-board Sound MCU: Intel i8042 (UPI-41A @ 12.000 MHz), I/O 0x82A0-0x82A3
//    - Optional Stereo Sound Module (Slot 0): Intel i8042 @ 12.000 MHz,
//        I/O 0x8080-0x80BF (returns ID 0x13 when module_id_mode == 1,
//        else mirrored i8042 DATA/STATUS at +0/+2)
//    - Dual R2R-style multiplying DACs:
//        P1 = 8-bit waveform (0x80 center), P2 = 8-bit volume (0x00..0xFF)
//        Signed 16-bit audio = s8(P1 - 0x80) * u8(P2)  [-32640 .. +32385]
//    - 64-tick boxcar anti-aliasing integrator (12 MHz -> 187.5 kHz) +
//      multiplier-free 6th-order Butterworth SVF reconstruction LPF
//      (fc ~ 3.58 kHz, -49 dB at ~9.9 kHz TDM carrier, flat passband) +
//      14.6 Hz AC-coupling DC blocker (removes Mode 3 sawtooth idle DC)
//    - On-board self-oscillating buzzer on System MCU P2[5] (mixed post-LPF)
//    - Firmware sound modes (253006-001.u16, selected by MCU RAM[0x50]):
//        Mode 1 = bit 0: 4 sine voices        (~9.1-9.9 kHz TDM loop)
//        Mode 2 = bit 1: sine + noise voices  (~7.6-8.2 kHz TDM loop)
//        Mode 3 = bit 2: raw sawtooth voices
//        Mode 4 = bit 3: host-streamed direct DAC (P2 = 0x80, P1 = host byte)
//============================================================================

`default_nettype none

module mindset_sound #(
    parameter bit LPF_EN      = 1'b1,
    parameter bit DC_BLOCK_EN = 1'b1
) (
    input  logic        clk,
    input  logic        reset,
    input  logic        ce_12m,

    // Enable optional Stereo Sound Module in Slot 0 (0x8080-0x80BF)
    input  logic        stereo_en,
    // 1 = Slot 0 returns module ID (0x13), 0 = active i8042 registers
    input  logic        module_id_mode,

    // On-board self-oscillating buzzer on System MCU P2[5] (active-high here: ~sys_p2_out[5])
    input  logic        beeper_on,
    input  logic [15:0] beeper_hz,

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
    logic [7:0]  ob_dbg_a, ob_dbg_r6, ob_dbg_r7;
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
        .dbg_a        (ob_dbg_a),
        .dbg_r6       (ob_dbg_r6),
        .dbg_r7       (ob_dbg_r7)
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
    logic [7:0]  st_dbg_a, st_dbg_r6, st_dbg_r7;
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
        .dbg_a        (st_dbg_a),
        .dbg_r6       (st_dbg_r6),
        .dbg_r7       (st_dbg_r7)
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
    // 64-Tick Boxcar Integrator (12 MHz -> 187.5 kHz) + Pipelined 6th-Order
    // Multiplier-Free Butterworth SVF (fc ~ 3.58 kHz) + 14.6 Hz DC Blocker
    //   - Boxcar averages every 64 ce_12m ticks (no high-frequency TDM aliasing)
    //     and scales exact 64x sum into Q19.10 (29-bit signed: <<< 4).
    //   - 3 cascaded Chamberlin SVF biquads (f = 1/8 = >>> 3) preserve the full
    //     Mindset 0-3.5 kHz audio band while rejecting the ~9.9 kHz 4-voice TDM
    //     carrier by ~49 dB (~-39 dB at ~8.2 kHz Mode 2 carrier).
    //   - 1st-order high-pass DC blocker (alpha = 2^-11 in 40-bit Q19.21) removes
    //     static DC offset from Mode 3 sawtooth idle voices cleanly without pop.
    // -------------------------------------------------------------------------
    logic [5:0] lpf_div;
    logic       ce_lpf;
    always_ff @(posedge clk) begin
        if (reset)
            lpf_div <= 6'd0;
        else if (ce_12m)
            lpf_div <= lpf_div + 6'd1;
    end
    assign ce_lpf = ce_12m && (lpf_div == 6'd63);

    logic signed [21:0] ob_acc, st_acc;
    logic signed [21:0] ob_acc_next, st_acc_next;
    assign ob_acc_next = ob_acc + $signed({{6{ob_prod[15]}}, ob_prod[15:0]});
    assign st_acc_next = st_acc + $signed({{6{st_prod[15]}}, st_prod[15:0]});

    logic signed [28:0] ob_in_fp, st_in_fp;
    assign ob_in_fp = $signed({{3{ob_acc_next[21]}}, ob_acc_next, 4'd0});
    assign st_in_fp = $signed({{3{st_acc_next[21]}}, st_acc_next, 4'd0});

    logic signed [28:0] ob_lp0, ob_bp0, ob_lp1, ob_bp1, ob_lp2, ob_bp2;
    logic signed [28:0] st_lp0, st_bp0, st_lp1, st_bp1, st_lp2, st_bp2;

    logic signed [28:0] ob_hp0, ob_bp0_n, ob_lp0_n;
    logic signed [28:0] ob_hp1, ob_bp1_n, ob_lp1_n;
    logic signed [28:0] ob_hp2, ob_bp2_n, ob_lp2_n;
    logic signed [28:0] st_hp0, st_bp0_n, st_lp0_n;
    logic signed [28:0] st_hp1, st_bp1_n, st_lp1_n;
    logic signed [28:0] st_hp2, st_bp2_n, st_lp2_n;

    always_comb begin
        // On-board channel (Left / Mono)
        // Stage 0: d0 = 2 - 1/16 = 1.9375
        ob_hp0   = ob_in_fp - ob_lp0 - ((ob_bp0 <<< 1) - (ob_bp0 >>> 4));
        ob_bp0_n = ob_bp0 + (ob_hp0 >>> 3);
        ob_lp0_n = ob_lp0 + (ob_bp0_n >>> 3);

        // Stage 1: d1 = 1 + 1/2 - 1/16 = 1.4375
        ob_hp1   = ob_lp0 - ob_lp1 - (ob_bp1 + (ob_bp1 >>> 1) - (ob_bp1 >>> 4));
        ob_bp1_n = ob_bp1 + (ob_hp1 >>> 3);
        ob_lp1_n = ob_lp1 + (ob_bp1_n >>> 3);

        // Stage 2: d2 = 1/2 + 1/16 = 0.5625
        ob_hp2   = ob_lp1 - ob_lp2 - ((ob_bp2 >>> 1) + (ob_bp2 >>> 4));
        ob_bp2_n = ob_bp2 + (ob_hp2 >>> 3);
        ob_lp2_n = ob_lp2 + (ob_bp2_n >>> 3);

        // Stereo Slot 0 channel (Right)
        st_hp0   = st_in_fp - st_lp0 - ((st_bp0 <<< 1) - (st_bp0 >>> 4));
        st_bp0_n = st_bp0 + (st_hp0 >>> 3);
        st_lp0_n = st_lp0 + (st_bp0_n >>> 3);

        st_hp1   = st_lp0 - st_lp1 - (st_bp1 + (st_bp1 >>> 1) - (st_bp1 >>> 4));
        st_bp1_n = st_bp1 + (st_hp1 >>> 3);
        st_lp1_n = st_lp1 + (st_bp1_n >>> 3);

        st_hp2   = st_lp1 - st_lp2 - ((st_bp2 >>> 1) + (st_bp2 >>> 4));
        st_bp2_n = st_bp2 + (st_hp2 >>> 3);
        st_lp2_n = st_lp2 + (st_bp2_n >>> 3);
    end

    logic signed [39:0] ob_dc, st_dc;
    logic signed [39:0] ob_lp2_ext, ob_dc_diff;
    logic signed [39:0] st_lp2_ext, st_dc_diff;
    assign ob_lp2_ext = $signed({ob_lp2, 11'd0});
    assign ob_dc_diff = ob_lp2_ext - ob_dc;
    assign st_lp2_ext = $signed({st_lp2, 11'd0});
    assign st_dc_diff = st_lp2_ext - st_dc;

    /* verilator lint_off UNUSEDSIGNAL */
    logic signed [28:0] ob_ac_fp, st_ac_fp;
    assign ob_ac_fp = DC_BLOCK_EN ? (ob_lp2 - $signed(ob_dc[39:11])) : ob_lp2;
    assign st_ac_fp = DC_BLOCK_EN ? (st_lp2 - $signed(st_dc[39:11])) : st_lp2;

    function automatic logic [15:0] sat_q19_10_to_s16(input logic signed [28:0] v);
        logic signed [18:0] hi;
        hi = $signed(v[28:10]);
        if (hi > 19'sd32767)
            return 16'h7FFF;
        else if (hi < -19'sd32768)
            return 16'h8000;
        else
            return hi[15:0];
    endfunction
    /* verilator lint_on UNUSEDSIGNAL */

    // On-board self-oscillating buzzer NCO (187.5 kHz tick rate, ~-18 dBFS square wave)
    localparam logic [18:0] BEEPER_RATE       = 19'd187500;
    localparam logic signed [16:0] BEEPER_AMP = 17'sd4096;

    logic [18:0]        beeper_ph;
    logic               beeper_hi;
    logic signed [16:0] beep_sample;
    logic [15:0]        dac_l, dac_r;

    assign beep_sample = (beeper_on && (beeper_hz != 16'd0))
                         ? (beeper_hi ? BEEPER_AMP : -BEEPER_AMP)
                         : 17'sd0;
    assign dac_l = LPF_EN ? sat_q19_10_to_s16(ob_ac_fp)
                          : ob_prod[15:0];
    assign dac_r = LPF_EN ? (stereo_en ? sat_q19_10_to_s16(st_ac_fp) : sat_q19_10_to_s16(ob_ac_fp))
                          : (stereo_en ? st_prod[15:0] : ob_prod[15:0]);

    function automatic logic [15:0] mix_sat_s16(
        input logic [15:0]        dac_s16,
        input logic signed [16:0] add_s17
    );
        logic signed [17:0] sum;
        sum = $signed({{2{dac_s16[15]}}, dac_s16}) + $signed({add_s17[16], add_s17});
        if (sum > 18'sd32767)
            return 16'h7FFF;
        else if (sum < -18'sd32768)
            return 16'h8000;
        else
            return sum[15:0];
    endfunction

    always_ff @(posedge clk) begin
        if (reset) begin
            ob_acc    <= 22'sd0;
            st_acc    <= 22'sd0;
            ob_lp0    <= 29'sd0;
            ob_bp0    <= 29'sd0;
            ob_lp1    <= 29'sd0;
            ob_bp1    <= 29'sd0;
            ob_lp2    <= 29'sd0;
            ob_bp2    <= 29'sd0;
            st_lp0    <= 29'sd0;
            st_bp0    <= 29'sd0;
            st_lp1    <= 29'sd0;
            st_bp1    <= 29'sd0;
            st_lp2    <= 29'sd0;
            st_bp2    <= 29'sd0;
            ob_dc     <= 40'sd0;
            st_dc     <= 40'sd0;
            beeper_ph <= 19'd0;
            beeper_hi <= 1'b0;
            audio_l   <= 16'h0000;
            audio_r   <= 16'h0000;
        end else begin
            if (ce_12m) begin
                if (lpf_div == 6'd63) begin
                    ob_acc <= 22'sd0;
                    st_acc <= 22'sd0;
                end else begin
                    ob_acc <= ob_acc_next;
                    st_acc <= stereo_en ? st_acc_next : 22'sd0;
                end
            end

            if (ce_lpf) begin
                ob_lp0 <= ob_lp0_n;
                ob_bp0 <= ob_bp0_n;
                ob_lp1 <= ob_lp1_n;
                ob_bp1 <= ob_bp1_n;
                ob_lp2 <= ob_lp2_n;
                ob_bp2 <= ob_bp2_n;
                ob_dc  <= ob_dc + (ob_dc_diff >>> 11);

                if (stereo_en) begin
                    st_lp0 <= st_lp0_n;
                    st_bp0 <= st_bp0_n;
                    st_lp1 <= st_lp1_n;
                    st_bp1 <= st_bp1_n;
                    st_lp2 <= st_lp2_n;
                    st_bp2 <= st_bp2_n;
                    st_dc  <= st_dc + (st_dc_diff >>> 11);
                end else begin
                    st_lp0 <= 29'sd0;
                    st_bp0 <= 29'sd0;
                    st_lp1 <= 29'sd0;
                    st_bp1 <= 29'sd0;
                    st_lp2 <= 29'sd0;
                    st_bp2 <= 29'sd0;
                    st_dc  <= 40'sd0;
                end

                if (beeper_on && (beeper_hz != 16'd0)) begin
                    logic [18:0] ph_next;
                    ph_next = beeper_ph + {2'b00, beeper_hz, 1'b0};
                    if (ph_next >= BEEPER_RATE) begin
                        beeper_ph <= ph_next - BEEPER_RATE;
                        beeper_hi <= ~beeper_hi;
                    end else begin
                        beeper_ph <= ph_next;
                    end
                end else begin
                    beeper_ph <= 19'd0;
                    beeper_hi <= 1'b0;
                end
            end

            audio_l <= mix_sat_s16(dac_l, beep_sample);
            audio_r <= mix_sat_s16(dac_r, beep_sample);
        end
    end

endmodule
