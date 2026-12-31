//============================================================================
//  1984 Mindset Personal Computer - MiSTer SD-Backed NVRAM Controller (VD3)
//
//  Persists System MCU 32-byte NVRAM (RAM[0x20-0x3F]) and optional Cart 1/2
//  4 KB Hybrid NVRAM (0x90000 / 0xD0000) to/from a MiSTer SD .SAV/.NVR image
//  mounted on hps_io VD3 (BLKSZ=2, 512 bytes/block):
//
//    LBA  0      (512 B) : System MCU 32-byte NVRAM in bytes [0..31]
//    LBA  1..8   (4 KB)  : Cart 1 4 KB Hybrid NVRAM (when img_size >= 4608)
//    LBA  9..16  (4 KB)  : Cart 2 4 KB Hybrid NVRAM (when img_size >= 8704)
//
//  - Mounting an image (img_mounted with img_size != 0) automatically loads
//    all covered blocks while asserting bk_loading (holding core reset so
//    System NVRAM is restored before the System MCU reaches PC=0x100).
//  - Manual save: rising edge of bk_save_btn (OSD "Save NVRAM").
//  - Autosave: when autosave_en=1 and nv_dirty_pulse fires (System config
//    bytes 0x09..0x1F or Cart 1/2 hybrid NVRAM modified — never on ticking
//    RTC bytes 0x00..0x08), waits AUTOSAVE_DELAY_CLKS (~2 s) then saves.
//============================================================================

`default_nettype none

module mindset_nvram_sd #(
    parameter int unsigned AUTOSAVE_DELAY_CLKS = 32'd57_272_726 // ~2.0 s @ 28.636 MHz
) (
    input  logic        clk,
    input  logic        reset,

    // OSD controls
    input  logic        bk_save_btn,      // OSD "Save NVRAM" trigger (rising-edge)
    input  logic        autosave_en,      // OSD "NVRAM Autosave" enable
    input  logic        nv_dirty_pulse,   // 1-clk pulse when persistent NVRAM changes

    // Status outputs
    output logic        bk_ena,           // 1 = NVRAM image mounted on VD3
    output logic        bk_loading,       // 1 = restoring from SD (hold core reset)
    output logic        bk_busy,          // 1 = load or save transfer in progress

    // MiSTer hps_io VD3 interface (BLKSZ=2 = 512 B)
    input  logic        img_mounted,
    input  logic        img_readonly,
    input  logic [63:0] img_size,

    output logic [31:0] sd_lba,
    output logic        sd_rd,
    output logic        sd_wr,
    input  logic        sd_ack,
    input  logic [8:0]  sd_buff_addr,
    input  logic [7:0]  sd_buff_dout,
    output logic [7:0]  sd_buff_din,
    input  logic        sd_buff_wr,

    // Core NVRAM restore write port (mindset_top)
    output logic        bk_nv_wr,
    output logic [1:0]  bk_nv_sel,        // 0=Sys 32B, 1=Cart1 4KB, 2=Cart2 4KB
    output logic [11:0] bk_nv_addr,
    output logic [7:0]  bk_nv_wdata,

    // Core NVRAM save readback ports (mindset_top)
    output logic [4:0]  sys_nvram_raddr,
    input  logic [7:0]  sys_nvram_rdata,
    output logic        cart_nv_rd_en,
    output logic [1:0]  cart_nv_rd_sel,   // 1=Cart1 4KB, 3=Cart2 4KB
    output logic [15:0] cart_nv_rd_addr,
    input  logic [7:0]  cart_nv_rd_data
);

    typedef enum logic [2:0] {
        ST_IDLE      = 3'd0,
        ST_LOAD_REQ  = 3'd1,
        ST_LOAD_WAIT = 3'd2,
        ST_SAVE_REQ  = 3'd3,
        ST_SAVE_WAIT = 3'd4
    } nv_sd_state_t;

    nv_sd_state_t state;
    logic         bk_ro;
    logic [4:0]   bk_blocks;      // 1 (Sys only), 9 (+Cart1), or 17 (+Cart1 & Cart2)
    logic [4:0]   cur_lba;
    logic         sd_ack_seen;

    logic         save_btn_prev;
    logic         save_pending;
    logic         dirty_pend;
    logic [27:0]  autosave_cnt;

    assign bk_loading = (state == ST_LOAD_REQ) || (state == ST_LOAD_WAIT);
    assign bk_busy    = (state != ST_IDLE);
    assign sd_lba     = {27'd0, cur_lba};

    // Combinational save readback path -> sd_buff_din
    logic [2:0] cart_blk_off;
    always_comb begin
        sys_nvram_raddr = sd_buff_addr[4:0];
        cart_nv_rd_en   = 1'b0;
        cart_nv_rd_sel  = 2'd1;
        cart_nv_rd_addr = 16'd0;
        cart_blk_off    = 3'd0;
        sd_buff_din     = 8'h00;

        if (state == ST_SAVE_WAIT) begin
            if (cur_lba == 5'd0) begin
                sd_buff_din = (sd_buff_addr[8:5] == 4'd0) ? sys_nvram_rdata : 8'h00;
            end else if (cur_lba <= 5'd8) begin
                cart_blk_off    = cur_lba[2:0] - 3'd1;
                cart_nv_rd_en   = 1'b1;
                cart_nv_rd_sel  = 2'd1; // Cart 1 4 KB Hybrid NVRAM
                cart_nv_rd_addr = {4'd0, cart_blk_off, sd_buff_addr};
                sd_buff_din     = cart_nv_rd_data;
            end else begin
                cart_blk_off    = cur_lba[2:0] - 3'd1; // 9..16 -> 0..7 (mod 8)
                cart_nv_rd_en   = 1'b1;
                cart_nv_rd_sel  = 2'd3; // Cart 2 4 KB Hybrid NVRAM
                cart_nv_rd_addr = {4'd0, cart_blk_off, sd_buff_addr};
                sd_buff_din     = cart_nv_rd_data;
            end
        end
    end

    // Combinational restore write strobes during ST_LOAD_WAIT
    logic [2:0] load_blk_off;
    always_comb begin
        bk_nv_wr     = 1'b0;
        bk_nv_sel    = 2'd0;
        bk_nv_addr   = 12'd0;
        bk_nv_wdata  = sd_buff_dout;
        load_blk_off = 3'd0;

        if ((state == ST_LOAD_REQ || state == ST_LOAD_WAIT) && sd_buff_wr) begin
            if (cur_lba == 5'd0) begin
                if (sd_buff_addr[8:5] == 4'd0) begin
                    bk_nv_wr   = 1'b1;
                    bk_nv_sel  = 2'd0;
                    bk_nv_addr = {7'd0, sd_buff_addr[4:0]};
                end
            end else if (cur_lba <= 5'd8) begin
                load_blk_off = cur_lba[2:0] - 3'd1;
                bk_nv_wr     = 1'b1;
                bk_nv_sel    = 2'd1;
                bk_nv_addr   = {load_blk_off, sd_buff_addr};
            end else begin
                load_blk_off = cur_lba[2:0] - 3'd1; // 9..16 -> 0..7
                bk_nv_wr     = 1'b1;
                bk_nv_sel    = 2'd2;
                bk_nv_addr   = {load_blk_off, sd_buff_addr};
            end
        end
    end

    always_ff @(posedge clk or posedge reset) begin
        if (reset) begin
            state         <= ST_IDLE;
            bk_ena        <= 1'b0;
            bk_ro         <= 1'b0;
            bk_blocks     <= 5'd0;
            cur_lba       <= 5'd0;
            sd_rd         <= 1'b0;
            sd_wr         <= 1'b0;
            sd_ack_seen   <= 1'b0;
            save_btn_prev <= 1'b0;
            save_pending  <= 1'b0;
            dirty_pend    <= 1'b0;
            autosave_cnt  <= 28'd0;
        end else begin
            save_btn_prev <= bk_save_btn;

            // Manual Save NVRAM trigger (rising edge)
            if (bk_save_btn && !save_btn_prev && bk_ena && !bk_ro)
                save_pending <= 1'b1;

            // Autosave dirty tracking + debounce timer
            if (!autosave_en || !bk_ena || bk_ro) begin
                dirty_pend   <= 1'b0;
                autosave_cnt <= 28'd0;
            end else if (nv_dirty_pulse) begin
                dirty_pend   <= 1'b1;
                autosave_cnt <= 28'(AUTOSAVE_DELAY_CLKS);
            end else if (dirty_pend && (autosave_cnt != 28'd0)) begin
                autosave_cnt <= autosave_cnt - 28'd1;
            end

            // Image mount / unmount event on VD3
            if (img_mounted) begin
                sd_rd        <= 1'b0;
                sd_wr        <= 1'b0;
                sd_ack_seen  <= 1'b0;
                save_pending <= 1'b0;
                dirty_pend   <= 1'b0;
                autosave_cnt <= 28'd0;
                if (img_size == 64'd0) begin
                    bk_ena    <= 1'b0;
                    bk_ro     <= 1'b0;
                    bk_blocks <= 5'd0;
                    state     <= ST_IDLE;
                end else begin
                    bk_ena    <= 1'b1;
                    bk_ro     <= img_readonly;
                    if (img_size >= 64'd8704)
                        bk_blocks <= 5'd17; // Sys 32B + Cart1 4KB + Cart2 4KB
                    else if (img_size >= 64'd4608)
                        bk_blocks <= 5'd9;  // Sys 32B + Cart1 4KB
                    else
                        bk_blocks <= 5'd1;  // Sys 32B (512B or 32B image)
                    cur_lba <= 5'd0;
                    state   <= ST_LOAD_REQ;
                end
            end else begin
                case (state)
                    ST_IDLE: begin
                        if (bk_ena && !bk_ro && (save_pending || (dirty_pend && (autosave_cnt == 28'd0)))) begin
                            save_pending <= 1'b0;
                            dirty_pend   <= 1'b0;
                            cur_lba      <= 5'd0;
                            state        <= ST_SAVE_REQ;
                        end
                    end

                    ST_LOAD_REQ: begin
                        sd_rd       <= 1'b1;
                        sd_ack_seen <= 1'b0;
                        state       <= ST_LOAD_WAIT;
                    end

                    ST_LOAD_WAIT: begin
                        if (sd_ack) begin
                            sd_rd       <= 1'b0;
                            sd_ack_seen <= 1'b1;
                        end else if (sd_ack_seen) begin
                            if ((cur_lba + 5'd1) >= bk_blocks) begin
                                state <= ST_IDLE;
                            end else begin
                                cur_lba <= cur_lba + 5'd1;
                                state   <= ST_LOAD_REQ;
                            end
                        end
                    end

                    ST_SAVE_REQ: begin
                        sd_wr       <= 1'b1;
                        sd_ack_seen <= 1'b0;
                        state       <= ST_SAVE_WAIT;
                    end

                    ST_SAVE_WAIT: begin
                        if (sd_ack) begin
                            sd_wr       <= 1'b0;
                            sd_ack_seen <= 1'b1;
                        end else if (sd_ack_seen) begin
                            if ((cur_lba + 5'd1) >= bk_blocks) begin
                                state <= ST_IDLE;
                            end else begin
                                cur_lba <= cur_lba + 5'd1;
                                state   <= ST_SAVE_REQ;
                            end
                        end
                    end

                    default: state <= ST_IDLE;
                endcase
            end
        end
    end

endmodule
