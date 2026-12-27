//============================================================================
//  1984 Mindset Personal Computer - MiSTer FPGA Core
//  Custom Graphics Co-Processor (GCP Blitter) - I/O 0x8300 - 0x8301
//
//  Implements the Mindset hardware BitBLT engine per MAME src/mame/misc/mindset.cpp:
//    - Triggered by I/O write to 0x8300
//    - Reads mailbox header at 0xBFD76 (global_mode), 0xBFD78 (packet_adr),
//      0xBFD7A (packet_seg), executes 14-word big-endian blit descriptor for
//      global_mode 0x0005 / 0x0101 (bit 1 = 0x0002 raises GCP interrupt),
//      and writes status | (collided ? 0x0700 : 0x0300) to 0xBFD74
//    - Hardware collision detection (mode[7], kmask[11:8]=mask, kmask[3:0]=val,
//      mode[10]=all-except invert) compares old destination pixels before write
//    - GCP interrupt (global_mode[1] or collision) cleared by write to 0x8340
//    - Modes:
//        * Pattern Fill (mode[9])
//        * Fast Word Copy (mode[14])
//        * General Bit-Shifted ROP Blit (barrel shifter w/ preload, 8 ROPs,
//          rmask, rotated wmask, start/mid/end edge masks, source inc/fixed,
//          and 1/2/4/8 bpp transparent pixel masking)
//    - Right-to-left copies (mode[5]): the BIOS sets this bit for INT EFh AH=08h
//      DX bits 2/3 and then gives the addresses of the right-hand words but
//      the shifts of the left edge. No document describes the bit; working
//      through each row backwards is a guess that fits these packets.
//    - Supports both aligned (1-cycle) and unaligned (2-cycle) 16-bit bus accesses
//============================================================================

`default_nettype none

module mindset_gcp (
    input  logic        clk,
    input  logic        reset,

    // I/O trigger port (0x8300 - 0x8301)
    input  logic        io_access,
    input  logic        io_wr_en,
    output logic [15:0] io_rdata,
    output logic        io_ack,

    // GCP interrupt clear strobe (0x8340-0x835F write, -RHB IRST) and active-high IRQ output
    input  logic        irq_clr,
    output logic        gcp_irq,

    // Bus-master memory interface (connected to mindset_top Memory Arbiter)
    output logic        mem_req,
    output logic [19:1] mem_addr,
    output logic        mem_wr_en,
    output logic [1:0]  mem_bytesel,
    output logic [15:0] mem_wdata,
    input  logic [15:0] mem_rdata,
    input  logic        mem_ack,

    output logic        busy
);

    // Byte-swap helper matching MAME sw(u16)
    function automatic logic [15:0] sw16(input logic [15:0] d);
        return {d[7:0], d[15:8]};
    endfunction

    // Bitmask helper matching MAME msk(k) = (1 << k) - 1 for k in 0..16
    function automatic logic [15:0] low_mask(input logic [4:0] k);
        /* verilator lint_off UNUSEDSIGNAL */
        logic [16:0] m;
        /* verilator lint_on UNUSEDSIGNAL */
        m = (17'd1 << k) - 17'd1;
        return m[15:0];
    endfunction

    // =========================================================================
    // Low-Level Aligned / Unaligned 16-bit Word Memory Sub-FSM
    // =========================================================================
    typedef enum logic [1:0] {
        BUS_IDLE = 2'd0,
        BUS_LO   = 2'd1,
        BUS_HI   = 2'd2
    } bus_state_t;

    bus_state_t  bus_state;
    logic        bus_wr;
    logic [19:0] bus_addr_b;
    logic [15:0] bus_wdata_r;
    logic [7:0]  bus_rd_lo;

    // Control signals driven by Main GCP FSM
    logic        op_start;
    logic        op_wr;
    logic [19:0] op_addr;
    logic [15:0] op_wdata;
    logic        op_done;
    logic [15:0] op_rdata;

    logic [19:1] bus_addr_next;
    assign bus_addr_next = bus_addr_b[19:1] + 19'd1;

    always_comb begin
        mem_req     = 1'b0;
        mem_addr    = 19'd0;
        mem_wr_en   = 1'b0;
        mem_bytesel = 2'b00;
        mem_wdata   = 16'h0000;

        case (bus_state)
            BUS_LO: begin
                mem_req   = 1'b1;
                mem_addr  = bus_addr_b[19:1];
                mem_wr_en = bus_wr;
                if (!bus_addr_b[0]) begin
                    mem_bytesel = 2'b11;
                    mem_wdata   = bus_wdata_r;
                end else begin
                    mem_bytesel = 2'b10;
                    mem_wdata   = {bus_wdata_r[7:0], bus_wdata_r[7:0]};
                end
            end
            BUS_HI: begin
                mem_req     = 1'b1;
                mem_addr    = bus_addr_next;
                mem_wr_en   = bus_wr;
                mem_bytesel = 2'b01;
                mem_wdata   = {bus_wdata_r[15:8], bus_wdata_r[15:8]};
            end
            default: ;
        endcase
    end

    // Combinational completion of current 16-bit word memory operation
    always_comb begin
        op_done  = 1'b0;
        op_rdata = 16'h0000;
        if (bus_state == BUS_LO && mem_ack && !bus_addr_b[0]) begin
            op_done  = 1'b1;
            op_rdata = mem_rdata;
        end else if (bus_state == BUS_HI && mem_ack) begin
            op_done  = 1'b1;
            op_rdata = {mem_rdata[7:0], bus_rd_lo};
        end
    end

    always_ff @(posedge clk or posedge reset) begin
        if (reset) begin
            bus_state   <= BUS_IDLE;
            bus_wr      <= 1'b0;
            bus_addr_b  <= 20'd0;
            bus_wdata_r <= 16'h0000;
            bus_rd_lo   <= 8'h00;
        end else begin
            case (bus_state)
                BUS_IDLE: begin
                    if (op_start) begin
                        bus_wr      <= op_wr;
                        bus_addr_b  <= op_addr;
                        bus_wdata_r <= op_wdata;
                        bus_state   <= BUS_LO;
                    end
                end
                BUS_LO: begin
                    if (mem_ack) begin
                        if (!bus_addr_b[0]) begin
                            bus_state <= BUS_IDLE;
                        end else begin
                            bus_rd_lo <= mem_rdata[15:8];
                            bus_state <= BUS_HI;
                        end
                    end
                end
                BUS_HI: begin
                    if (mem_ack)
                        bus_state <= BUS_IDLE;
                end
                default: bus_state <= BUS_IDLE;
            endcase
        end
    end

    // =========================================================================
    // Main GCP State Machine & Blit Descriptor Registers
    // =========================================================================
    typedef enum logic [4:0] {
        ST_IDLE          = 5'd0,
        ST_HDR_MODE      = 5'd1,
        ST_HDR_ADR       = 5'd2,
        ST_HDR_SEG       = 5'd3,
        ST_HDR_CHECK     = 5'd4,
        ST_PKT_FETCH     = 5'd5,
        ST_BLIT_DISPATCH = 5'd6,
        // Pattern fill (mode[9])
        ST_PAT_RD        = 5'd7,
        ST_PAT_WR        = 5'd8,
        // Fast word copy (mode[14])
        ST_FAST_RD       = 5'd9,
        ST_FAST_WR       = 5'd10,
        // General bit-shifted ROP blit
        ST_GEN_ROW_INIT  = 5'd11,
        ST_GEN_PRELOAD   = 5'd12,
        ST_GEN_RD_SRC    = 5'd13,
        ST_GEN_RD_DST    = 5'd14,
        ST_GEN_WR_DST    = 5'd15,
        // Completion status update at 0xBFD74
        ST_DONE_RD       = 5'd16,
        ST_DONE_WR       = 5'd17
    } gcp_state_t;

    gcp_state_t state;
    assign busy = (state != ST_IDLE);

    // Mailbox header registers
    logic [15:0] global_mode;
    logic [15:0] packet_adr;
    logic [15:0] packet_seg;
    logic [3:0]  pkt_idx;

    // 14-word blit packet registers
    /* verilator lint_off UNUSEDSIGNAL */
    logic [15:0] mode;
    logic [15:0] src_sft;
    logic [15:0] dst_sft;
    logic [15:0] kmask;
    /* verilator lint_on UNUSEDSIGNAL */
    logic [15:0] src_adr;
    logic [15:0] dst_adr;
    logic [15:0] width;
    logic [15:0] height;
    logic [15:0] sy;
    logic [15:0] dy;
    logic [15:0] rmask;
    logic [15:0] src_seg;
    logic [15:0] dst_seg;
    logic [15:0] wmask;

    // Working blit loop registers
    logic [15:0] row_cnt;
    logic [15:0] word_cnt;
    logic [15:0] nw_total;
    logic [15:0] src_cadr;
    logic [15:0] dst_cadr;
    logic [15:0] tmp_word;
    logic [15:0] prev_src;
    logic [15:0] src_shifted;
    logic [15:0] swmask, mwmask, ewmask, cmask;
    logic        preload;
    logic [3:0]  shift_r;
    logic        src_extra;
    logic [15:0] word_step;
    assign word_step = mode[5] ? 16'hFFFE : 16'h0002;
    // Right to left without preload, the last destination word needs nothing
    // to the left of the source: stay on its first word (the mask hides it).
    logic        src_at_left;
    assign src_at_left = mode[5] && !preload;
    logic [15:0] done_status;
    logic        collided;

    // Combinational setup calculations for General Blit (computed in ST_BLIT_DISPATCH)
    logic [15:0] calc_awmask, calc_swmask, calc_mwmask, calc_ewmask;
    logic        calc_preload;
    logic [3:0]  calc_shift_r;
    logic        calc_src_extra;
    logic [15:0] calc_gen_nw, calc_fast_nw;

    always_comb begin
        /* verilator lint_off UNUSEDSIGNAL */
        logic [31:0] wrot;
        logic [16:0] gen_bits;
        logic [16:0] fast_bits;
        logic [16:0] src_bits;
        /* verilator lint_on UNUSEDSIGNAL */
        logic [4:0]  sft_p1;
        logic [4:0]  end_k;

        wrot = {wmask, wmask} >> (4'd15 - dst_sft[3:0]);
        calc_awmask = wrot[15:0];

        sft_p1 = {1'b0, dst_sft[3:0]} + 5'd1;
        if (dst_sft >= width) begin
            end_k       = {1'b0, dst_sft[3:0] - width[3:0]} + 5'd1;
            calc_swmask = low_mask(sft_p1) & ~low_mask(end_k) & calc_awmask;
            calc_mwmask = 16'hFFFF & calc_awmask;
            calc_ewmask = calc_swmask;
        end else begin
            end_k       = {1'b0, (dst_sft[3:0] - width[3:0] + 4'd1)};
            calc_swmask = low_mask(sft_p1) & calc_awmask;
            calc_mwmask = 16'hFFFF & calc_awmask;
            calc_ewmask = (~low_mask(end_k)) & calc_awmask;
        end

        // 4-bit unsigned (src_sft - dst_sft):
        //   dst_sft <= src_sft (preload=0): shift right {prev_src, cur_src} by (src_sft - dst_sft)
        //   dst_sft >  src_sft (preload=1): shift right {prev_src, cur_src} by (16 + src_sft - dst_sft)
        // Avoids MAME's 32-bit right-shift truncation when preload=1 and dst_sft < 15.
        calc_preload = (dst_sft > src_sft);
        calc_shift_r = src_sft[3:0] - dst_sft[3:0];

        gen_bits    = {1'b0, width} + {13'd0, (4'd15 - dst_sft[3:0])} + 17'd15;
        calc_gen_nw = {3'd0, gen_bits[16:4]};

        // Right to left, the first source word needed is the one at src_adr, or
        // the one behind it when the row reads one word more than the source has.
        src_bits       = {1'b0, width} + {13'd0, (4'd15 - src_sft[3:0])} + 17'd15;
        calc_src_extra = (gen_bits[16:4] + {12'd0, calc_preload}) != src_bits[16:4];

        fast_bits    = {1'b0, width} + 17'd15;
        calc_fast_nw = {3'd0, fast_bits[16:4]};
    end

    // Combinational ROP blend + 1/2/4/8 bpp transparency (for ST_GEN_RD_DST -> ST_GEN_WR_DST)
    logic [15:0] dst_sw;
    logic [15:0] blend_out;
    logic [15:0] tmask_out;
    logic [15:0] eff_cmask;
    logic [15:0] gen_res_sw;

    assign dst_sw = sw16(op_rdata);

    always_comb begin
        case (mode[4:2])
            3'd0: blend_out =  src_shifted;
            3'd1: blend_out =  src_shifted & dst_sw;
            3'd2: blend_out =  src_shifted | dst_sw;
            3'd3: blend_out =  src_shifted ^ dst_sw;
            3'd4: blend_out = ~src_shifted;
            3'd5: blend_out = (~src_shifted) & dst_sw;
            3'd6: blend_out = (~src_shifted) | dst_sw;
            3'd7: blend_out = (~src_shifted) ^ dst_sw;
        endcase

        case (mode[12:11])
            2'd0: tmask_out = src_shifted;
            2'd1: tmask_out = {
                {2{|src_shifted[15:14]}}, {2{|src_shifted[13:12]}},
                {2{|src_shifted[11:10]}}, {2{|src_shifted[9:8]}},
                {2{|src_shifted[7:6]}},   {2{|src_shifted[5:4]}},
                {2{|src_shifted[3:2]}},   {2{|src_shifted[1:0]}}
            };
            2'd2: tmask_out = {
                {4{|src_shifted[15:12]}}, {4{|src_shifted[11:8]}},
                {4{|src_shifted[7:4]}},   {4{|src_shifted[3:0]}}
            };
            2'd3: tmask_out = {
                {8{|src_shifted[15:8]}},  {8{|src_shifted[7:0]}}
            };
        endcase

        eff_cmask  = mode[6] ? (cmask & tmask_out) : cmask;
        gen_res_sw = sw16((dst_sw & ~eff_cmask) | (blend_out & eff_cmask));
    end

    // Hardware collision detection: compare destination pixels BEFORE write
    // against kmask[11:8] (mask, 0 = don't care) and kmask[3:0] (value).
    // mode[10] ("all-except" mode, INT EFh AH=12h AL=1) inverts per-pixel match.
    logic       word_collided;
    logic [3:0] k_mask;
    logic [3:0] k_val;
    logic       all_except;
    assign k_mask     = kmask[11:8];
    assign k_val      = kmask[3:0];
    assign all_except = mode[10];

    always_comb begin
        word_collided = 1'b0;
        case (mode[12:11])
            2'd0: begin // 1 bpp (16 pixels)
                for (int p = 0; p < 16; p++) begin
                    if (eff_cmask[p] && ((((dst_sw[p] ^ k_val[0]) & k_mask[0]) == 1'b0) != all_except))
                        word_collided = 1'b1;
                end
            end
            2'd1: begin // 2 bpp (8 pixels)
                for (int p = 0; p < 8; p++) begin
                    if ((|eff_cmask[2*p +: 2]) && ((((dst_sw[2*p +: 2] ^ k_val[1:0]) & k_mask[1:0]) == 2'b00) != all_except))
                        word_collided = 1'b1;
                end
            end
            2'd2: begin // 4 bpp (4 pixels)
                for (int p = 0; p < 4; p++) begin
                    if ((|eff_cmask[4*p +: 4]) && ((((dst_sw[4*p +: 4] ^ k_val[3:0]) & k_mask[3:0]) == 4'b0000) != all_except))
                        word_collided = 1'b1;
                end
            end
            default: begin // 8 bpp (2 pixels)
                for (int p = 0; p < 2; p++) begin
                    if ((|eff_cmask[8*p +: 8]) && ((((dst_sw[8*p +: 4] ^ k_val[3:0]) & k_mask[3:0]) == 4'b0000) != all_except))
                        word_collided = 1'b1;
                end
            end
        endcase
    end

    // Physical address helpers
    logic [15:0] pkt_word_ofs;
    logic [19:0] pkt_phys_addr;
    logic [19:0] src_phys_addr;
    logic [19:0] dst_phys_addr;

    assign pkt_word_ofs  = packet_adr + {11'd0, pkt_idx, 1'b0};
    assign pkt_phys_addr = {packet_seg, 4'b0000} + {4'b0000, pkt_word_ofs};
    assign src_phys_addr = {src_seg,    4'b0000} + {4'b0000, src_cadr};
    assign dst_phys_addr = {dst_seg,    4'b0000} + {4'b0000, dst_cadr};

    // Drive memory operation request from GCP state when bus sub-FSM is IDLE
    always_comb begin
        op_start = 1'b0;
        op_wr    = 1'b0;
        op_addr  = 20'd0;
        op_wdata = 16'h0000;

        if (bus_state == BUS_IDLE) begin
            case (state)
                ST_HDR_MODE:    begin op_start = 1'b1; op_wr = 1'b0; op_addr = 20'hBFD76; end
                ST_HDR_ADR:     begin op_start = 1'b1; op_wr = 1'b0; op_addr = 20'hBFD78; end
                ST_HDR_SEG:     begin op_start = 1'b1; op_wr = 1'b0; op_addr = 20'hBFD7A; end
                ST_PKT_FETCH:   begin op_start = 1'b1; op_wr = 1'b0; op_addr = pkt_phys_addr; end
                ST_PAT_RD:      begin op_start = 1'b1; op_wr = 1'b0; op_addr = src_phys_addr; end
                ST_PAT_WR:      begin op_start = 1'b1; op_wr = 1'b1; op_addr = dst_phys_addr; op_wdata = tmp_word; end
                ST_FAST_RD:     begin op_start = 1'b1; op_wr = 1'b0; op_addr = src_phys_addr; end
                ST_FAST_WR:     begin op_start = 1'b1; op_wr = 1'b1; op_addr = dst_phys_addr; op_wdata = tmp_word; end
                ST_GEN_PRELOAD: begin op_start = 1'b1; op_wr = 1'b0; op_addr = src_phys_addr; end
                ST_GEN_RD_SRC:  begin op_start = 1'b1; op_wr = 1'b0; op_addr = src_phys_addr; end
                ST_GEN_RD_DST:  begin op_start = 1'b1; op_wr = 1'b0; op_addr = dst_phys_addr; end
                ST_GEN_WR_DST:  begin op_start = 1'b1; op_wr = 1'b1; op_addr = dst_phys_addr; op_wdata = tmp_word; end
                ST_DONE_RD:     begin op_start = 1'b1; op_wr = 1'b0; op_addr = 20'hBFD74; end
                ST_DONE_WR:     begin op_start = 1'b1; op_wr = 1'b1; op_addr = 20'hBFD74; op_wdata = done_status; end
                default: ;
            endcase
        end
    end

    // I/O trigger & Main GCP FSM sequential logic
    // Hold io_ack low for the duration of a write-triggered blit (matching real
    // Mindset GCP bus-master takeover & MAME synchronous gcp_w()) so back-to-back
    // blits can never be dropped or race ahead of 0xBFD74 / packet memory.
    logic io_fire;
    assign io_fire  = io_access && !io_ack && (state == ST_IDLE);
    assign io_rdata = 16'h0000;

    always_ff @(posedge clk or posedge reset) begin
        if (reset) begin
            io_ack      <= 1'b0;
            state       <= ST_IDLE;
            global_mode <= 16'h0000;
            packet_adr  <= 16'h0000;
            packet_seg  <= 16'h0000;
            pkt_idx     <= 4'd0;
            mode        <= 16'h0000;
            src_adr     <= 16'h0000;
            src_sft     <= 16'h0000;
            dst_adr     <= 16'h0000;
            dst_sft     <= 16'h0000;
            width       <= 16'h0000;
            height      <= 16'h0000;
            sy          <= 16'h0000;
            dy          <= 16'h0000;
            rmask       <= 16'h0000;
            src_seg     <= 16'h0000;
            dst_seg     <= 16'h0000;
            wmask       <= 16'h0000;
            kmask       <= 16'h0000;
            row_cnt     <= 16'h0000;
            word_cnt    <= 16'h0000;
            nw_total    <= 16'h0000;
            src_cadr    <= 16'h0000;
            dst_cadr    <= 16'h0000;
            tmp_word    <= 16'h0000;
            prev_src    <= 16'h0000;
            src_shifted <= 16'h0000;
            swmask      <= 16'h0000;
            mwmask      <= 16'h0000;
            ewmask      <= 16'h0000;
            cmask       <= 16'h0000;
            preload     <= 1'b0;
            shift_r     <= 4'd0;
            src_extra   <= 1'b0;
            done_status <= 16'h0000;
            collided    <= 1'b0;
            gcp_irq     <= 1'b0;
        end else begin
            io_ack <= 1'b0;
            if (irq_clr)
                gcp_irq <= 1'b0;

            case (state)
                ST_IDLE: begin
                    if (io_fire) begin
                        if (io_wr_en) begin
                            collided <= 1'b0;
                            state    <= ST_HDR_MODE;
                        end else
                            io_ack <= 1'b1;
                    end
                end

                ST_HDR_MODE: begin
                    if (op_done) begin
                        global_mode <= sw16(op_rdata);
                        state       <= ST_HDR_ADR;
                    end
                end

                ST_HDR_ADR: begin
                    if (op_done) begin
                        packet_adr <= sw16(op_rdata);
                        state      <= ST_HDR_SEG;
                    end
                end

                ST_HDR_SEG: begin
                    if (op_done) begin
                        packet_seg <= sw16(op_rdata);
                        state      <= ST_HDR_CHECK;
                    end
                end

                ST_HDR_CHECK: begin
                    if (((global_mode & 16'hFFFD) == 16'h0005) || ((global_mode & 16'hFFFD) == 16'h0101)) begin
                        pkt_idx <= 4'd0;
                        state   <= ST_PKT_FETCH;
                    end else begin
                        state   <= ST_DONE_RD;
                    end
                end

                ST_PKT_FETCH: begin
                    if (op_done) begin
                        logic [15:0] w;
                        w = sw16(op_rdata);
                        case (pkt_idx)
                            4'd0:  mode    <= w;
                            4'd1:  src_adr <= w;
                            4'd2:  src_sft <= w;
                            4'd3:  dst_adr <= w;
                            4'd4:  dst_sft <= w;
                            4'd5:  width   <= w;
                            4'd6:  height  <= w;
                            4'd7:  sy      <= w;
                            4'd8:  dy      <= w;
                            4'd9:  rmask   <= w;
                            4'd10: src_seg <= w;
                            4'd11: dst_seg <= w;
                            4'd12: wmask   <= w;
                            4'd13: kmask   <= w;
                            default: ;
                        endcase
                        if (pkt_idx == 4'd13)
                            state <= ST_BLIT_DISPATCH;
                        else
                            pkt_idx <= pkt_idx + 4'd1;
                    end
                end

                ST_BLIT_DISPATCH: begin
                    src_cadr <= src_adr;
                    dst_cadr <= dst_adr;

                    if (mode[9]) begin
                        // Pattern fill: copies 1 raw word width/2 times
                        if (width[15:1] == 15'd0)
                            state <= ST_DONE_RD;
                        else begin
                            word_cnt <= {1'b0, width[15:1]};
                            state    <= ST_PAT_RD;
                        end
                    end else if (mode[14]) begin
                        // Fast word copy
                        if (height == 16'd0 || calc_fast_nw == 16'd0)
                            state <= ST_DONE_RD;
                        else begin
                            row_cnt  <= height;
                            nw_total <= calc_fast_nw;
                            word_cnt <= calc_fast_nw;
                            state    <= ST_FAST_RD;
                        end
                    end else begin
                        // General bit-shifted ROP blit
                        if (height == 16'd0 || calc_gen_nw == 16'd0)
                            state <= ST_DONE_RD;
                        else begin
                            swmask     <= calc_swmask;
                            mwmask     <= calc_mwmask;
                            ewmask     <= calc_ewmask;
                            preload    <= calc_preload;
                            shift_r    <= calc_shift_r;
                            src_extra  <= calc_src_extra;
                            nw_total   <= calc_gen_nw;
                            row_cnt    <= height;
                            state      <= ST_GEN_ROW_INIT;
                        end
                    end
                end

                // --- Pattern Fill ---
                ST_PAT_RD: begin
                    if (op_done) begin
                        tmp_word <= op_rdata; // Raw unswapped word
                        state    <= ST_PAT_WR;
                    end
                end

                ST_PAT_WR: begin
                    if (op_done) begin
                        dst_cadr <= dst_cadr + 16'd2;
                        if (word_cnt == 16'd1)
                            state <= ST_DONE_RD;
                        else
                            word_cnt <= word_cnt - 16'd1;
                    end
                end

                // --- Fast Word Copy ---
                ST_FAST_RD: begin
                    if (op_done) begin
                        tmp_word <= op_rdata; // Raw unswapped word
                        state    <= ST_FAST_WR;
                    end
                end

                ST_FAST_WR: begin
                    if (op_done) begin
                        if (word_cnt == 16'd1) begin
                            if (row_cnt == 16'd1) begin
                                state <= ST_DONE_RD;
                            end else begin
                                row_cnt  <= row_cnt - 16'd1;
                                src_adr  <= src_adr + sy;
                                dst_adr  <= dst_adr + dy;
                                src_cadr <= src_adr + sy;
                                dst_cadr <= dst_adr + dy;
                                word_cnt <= nw_total;
                                state    <= ST_FAST_RD;
                            end
                        end else begin
                            word_cnt <= word_cnt - 16'd1;
                            src_cadr <= src_cadr + word_step;
                            dst_cadr <= dst_cadr + word_step;
                            state    <= ST_FAST_RD;
                        end
                    end
                end

                // --- General Bit-Shifted ROP Blit ---
                ST_GEN_ROW_INIT: begin
                    src_cadr <= src_adr + ((mode[5] && mode[8] && src_extra) ? 16'd2 : 16'd0);
                    dst_cadr <= dst_adr;
                    cmask    <= (mode[5] && nw_total != 16'd1) ? ewmask : swmask;
                    word_cnt <= nw_total;
                    prev_src <= 16'h0000;
                    state    <= (preload || mode[5]) ? ST_GEN_PRELOAD : ST_GEN_RD_SRC;
                end

                ST_GEN_PRELOAD: begin
                    if (op_done) begin
                        prev_src <= sw16(op_rdata);
                        if (mode[8] && !(src_at_left && word_cnt == 16'd1))
                            src_cadr <= src_cadr + word_step;
                        state <= ST_GEN_RD_SRC;
                    end
                end

                ST_GEN_RD_SRC: begin
                    if (op_done) begin
                        logic [15:0] cur_src;
                        /* verilator lint_off UNUSEDSIGNAL */
                        logic [31:0] shifted;
                        /* verilator lint_on UNUSEDSIGNAL */
                        cur_src     = sw16(op_rdata);
                        shifted     = (mode[5] ? {cur_src, prev_src} : {prev_src, cur_src}) >> shift_r;
                        prev_src    <= cur_src;
                        src_shifted <= shifted[15:0] & rmask;
                        state       <= ST_GEN_RD_DST;
                    end
                end

                ST_GEN_RD_DST: begin
                    if (op_done) begin
                        if (mode[7] && word_collided)
                            collided <= 1'b1;
                        tmp_word <= gen_res_sw;
                        state    <= ST_GEN_WR_DST;
                    end
                end

                ST_GEN_WR_DST: begin
                    if (op_done) begin
                        if (word_cnt == 16'd1) begin
                            if (row_cnt == 16'd1) begin
                                state <= ST_DONE_RD;
                            end else begin
                                row_cnt <= row_cnt - 16'd1;
                                if (mode[8])
                                    src_adr <= src_adr + sy;
                                dst_adr <= dst_adr + dy;
                                state   <= ST_GEN_ROW_INIT;
                            end
                        end else begin
                            logic [15:0] next_wc;
                            next_wc = word_cnt - 16'd1;
                            if (mode[8] && !(src_at_left && next_wc == 16'd1))
                                src_cadr <= src_cadr + word_step;
                            dst_cadr <= dst_cadr + word_step;
                            word_cnt <= next_wc;
                            cmask    <= (next_wc != 16'd1) ? mwmask : (mode[5] ? swmask : ewmask);
                            state    <= ST_GEN_RD_SRC;
                        end
                    end
                end

                // --- Completion Status Update at 0xBFD74 ---
                ST_DONE_RD: begin
                    if (op_done) begin
                        done_status <= op_rdata | (collided ? 16'h0700 : 16'h0300);
                        state       <= ST_DONE_WR;
                    end
                end

                ST_DONE_WR: begin
                    if (op_done) begin
                        if ((global_mode[1] || collided) && !irq_clr)
                            gcp_irq <= 1'b1;
                        io_ack <= 1'b1;
                        state  <= ST_IDLE;
                    end
                end

                default: state <= ST_IDLE;
            endcase
        end
    end

`ifdef VERILATOR
    logic dbg_log_gcp;
    initial dbg_log_gcp = ($test$plusargs("log-gcp") != 0);

    always_ff @(posedge clk) begin
        if (dbg_log_gcp) begin
            if (state == ST_HDR_CHECK && ((global_mode & 16'hFFFD) != 16'h0005) && ((global_mode & 16'hFFFD) != 16'h0101)) begin
                $display("GCP: gmode=%04X pkt=%04X:%04X (unhandled)",
                         global_mode, packet_seg, packet_adr);
            end else if (state == ST_BLIT_DISPATCH) begin
                $display("GCP: gmode=%04X pkt=%04X:%04X mode=%04X src=%04X:%04X.%X dst=%04X:%04X.%X sz=%Xx%X step=%X:%X mask=%04X:%04X k=%04X",
                         global_mode, packet_seg, packet_adr, mode,
                         src_seg, src_adr, src_sft[3:0],
                         dst_seg, dst_adr, dst_sft[3:0],
                         width, height, sy, dy, rmask, wmask, kmask);
            end else if (state == ST_DONE_RD && op_done && mode[7]) begin
                $display("GCP: collision %s", collided ? "hit" : "miss");
            end
        end
    end
`endif

endmodule
