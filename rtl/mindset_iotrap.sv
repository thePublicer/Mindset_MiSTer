//============================================================================
//  1984 Mindset Personal Computer - IBM PC Hardware I/O Trap
//
//  Matches MAME mindset.cpp:
//    - Any CPU I/O access to 0x0000 - 0x7FFF pushes a 2-word record into an
//      8-word hardware FIFO and asserts `trap_drq` (ORed into 80186 DRQ1):
//        Word 0: {is_read, addr[14:0]}
//        Word 1: is_read ? 16'h0000 : wdata
//    - 0x8040 - 0x8041 (read): DMA Channel 1 pops trapped words; when the
//      FIFO empties, deasserts `trap_drq` and latches `trap_int` (ORed into INT0).
//    - 0x8044 - 0x8045 (write): Enable IBM PC hardware I/O trap.
//    - 0x8048 - 0x8049 (read): Clears `trap_int`, returns 16'h0000.
//    - 0x804C - 0x804D (read): Disable IBM PC hardware I/O trap and flush FIFO
//      (used by BIOS FDC and Hard Disk BIOS v1.02 while they own DMA1).
//============================================================================

`default_nettype none

module mindset_iotrap (
    input  logic        clk,
    input  logic        reset,

    // Trapped IBM PC I/O window (0x0000 - 0x7FFF)
    input  logic        trap_access,    // 1-clk strobe on io_start in 0x0000-0x7FFF
    input  logic        trap_wr_en,
    input  logic [14:0] trap_addr,
    input  logic [15:0] trap_wdata,

    // DMA1 FIFO read port (0x8040 - 0x8041)
    input  logic        dma_rd,         // 1-clk strobe on io_start at 0x8040
    output logic [15:0] dma_rdata,

    // Enable / Disable / Interrupt clear ports (0x8044 W, 0x8048 R, 0x804C R)
    input  logic        trap_enable,    // 1-clk strobe on write to 0x8044
    input  logic        irq_clr,        // 1-clk strobe on read of 0x8048
    input  logic        trap_disable,   // 1-clk strobe on read of 0x804C

    // Outputs to 80186 PCB / CPU (ORed with FDC DRQ1 / INT0; reads also raise NMI)
    output logic        trap_drq,
    output logic        trap_int,
    output logic        trap_nmi
);

    logic        trap_en;
    logic        trap_read;
    logic [15:0] trap_data [0:7];
    logic [3:0]  trap_pos;
    logic [3:0]  trap_len;

    // Combinational readback of head word (latched by I/O arbiter on io_start)
    assign dma_rdata = (trap_pos < trap_len) ? trap_data[trap_pos[2:0]] : 16'h0000;

    always_ff @(posedge clk or posedge reset) begin
        if (reset) begin
            for (int i = 0; i < 8; i++)
                trap_data[i] <= 16'h0000;
            trap_en   <= 1'b1;
            trap_read <= 1'b0;
            trap_pos  <= 4'd0;
            trap_len  <= 4'd0;
            trap_drq  <= 1'b0;
            trap_int  <= 1'b0;
            trap_nmi  <= 1'b0;
        end else begin
            // Clear interrupt / NMI latch on read of 0x8048
            if (irq_clr) begin
                trap_int <= 1'b0;
                trap_nmi <= 1'b0;
            end

            // Enable/disable I/O trap window (0x8044 W / 0x804C R)
            if (trap_disable) begin
                trap_en   <= 1'b0;
                trap_read <= 1'b0;
                trap_pos  <= 4'd0;
                trap_len  <= 4'd0;
                trap_drq  <= 1'b0;
                trap_int  <= 1'b0;
                trap_nmi  <= 1'b0;
            end else if (trap_enable) begin
                trap_en  <= 1'b1;
            end

            // Push 2-word record on trapped I/O access in 0x0000 - 0x7FFF (when enabled)
            if (trap_access && trap_en && !trap_disable) begin
                if (trap_len <= 4'd6) begin
                    trap_data[trap_len[2:0]]       <= {~trap_wr_en, trap_addr};
                    trap_data[trap_len[2:0] + 3'd1] <= trap_wr_en ? trap_wdata : 16'h0000;
                    trap_len  <= trap_len + 4'd2;
                    trap_read <= trap_read | ~trap_wr_en;
                    trap_drq  <= 1'b1;
                end
            end

            // Pop 1 word on DMA read of 0x8040
            if (dma_rd && !trap_disable) begin
                if ((trap_pos + 4'd1) >= trap_len) begin
                    trap_drq  <= 1'b0;
                    trap_int  <= 1'b1;
                    trap_nmi  <= trap_nmi | trap_read;
                    trap_read <= 1'b0;
                    trap_pos  <= 4'd0;
                    trap_len  <= 4'd0;
                end else begin
                    trap_pos <= trap_pos + 4'd1;
                end
            end
        end
    end

endmodule
