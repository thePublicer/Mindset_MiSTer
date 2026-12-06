//============================================================================
//  1984 Mindset Personal Computer - MiSTer FPGA Core
//  Clock enable generator from single 28.636363 MHz (315/11 MHz) master clock
//============================================================================

`default_nettype none

module mindset_clocks (
    input  logic clk_sys,   // 28.636363 MHz (exact 315/11 MHz = 2 * 14.318181 MHz)
    input  logic reset,

    output logic ce_vdp_2x, // 28.636363 MHz (1/1) - progressive 640x400 / 752x480 scanout
    output logic ce_pix,    // 14.318181 MHz (1/2) - native NTSC VDP pixel clock
    output logic ce_syscpu, //  7.159091 MHz (1/4) - System i8042 MCU (14.318181 / 2)
    output logic ce_12m,    // 12.000000 MHz (44/105) - Sound i8042 MCUs (dedicated 12 MHz XTAL)
    output logic ce_6m,     //  6.000000 MHz (22/105) - Kbd i8749, 80186 CLKOUT ref, RS-232
    output logic ce_fdc     //  8.000000 MHz (88/315) - i8272A FDC (16 MHz / 2)
);

    assign ce_vdp_2x = 1'b1;

    // Exact integer dividers for 14.318181 MHz (/2) and 7.159091 MHz (/4)
    logic [1:0] div4;
    always_ff @(posedge clk_sys) begin
        if (reset)
            div4 <= 2'd0;
        else
            div4 <= div4 + 2'd1;
    end

    assign ce_pix    = (div4[0] == 1'b1);
    assign ce_syscpu = (div4 == 2'd3);

    // Exact rational phase accumulator for 12.000000 MHz:
    // (315/11 MHz) * (44/105) = 12.000000 MHz exactly (zero drift)
    logic [6:0] acc_12m;
    logic [7:0] sum_12m;
    assign sum_12m = {1'b0, acc_12m} + 8'd44;

    always_ff @(posedge clk_sys) begin
        if (reset) begin
            acc_12m <= 7'd0;
            ce_12m  <= 1'b0;
        end else if (sum_12m >= 8'd105) begin
            acc_12m <= sum_12m[6:0] - 7'd105;
            ce_12m  <= 1'b1;
        end else begin
            acc_12m <= sum_12m[6:0];
            ce_12m  <= 1'b0;
        end
    end

    // Exact rational phase accumulator for 6.000000 MHz:
    // (315/11 MHz) * (22/105) = 6.000000 MHz exactly (zero drift)
    logic [6:0] acc_6m;
    logic [7:0] sum_6m;
    assign sum_6m = {1'b0, acc_6m} + 8'd22;

    always_ff @(posedge clk_sys) begin
        if (reset) begin
            acc_6m <= 7'd0;
            ce_6m  <= 1'b0;
        end else if (sum_6m >= 8'd105) begin
            acc_6m <= sum_6m[6:0] - 7'd105;
            ce_6m  <= 1'b1;
        end else begin
            acc_6m <= sum_6m[6:0];
            ce_6m  <= 1'b0;
        end
    end

    // Exact rational phase accumulator for 8.000000 MHz:
    // (315/11 MHz) * (88/315) = 8.000000 MHz exactly (zero drift)
    logic [8:0] acc_fdc;
    logic [9:0] sum_fdc;
    assign sum_fdc = {1'b0, acc_fdc} + 10'd88;

    always_ff @(posedge clk_sys) begin
        if (reset) begin
            acc_fdc <= 9'd0;
            ce_fdc  <= 1'b0;
        end else if (sum_fdc >= 10'd315) begin
            acc_fdc <= sum_fdc[8:0] - 9'd315;
            ce_fdc  <= 1'b1;
        end else begin
            acc_fdc <= sum_fdc[8:0];
            ce_fdc  <= 1'b0;
        end
    end

endmodule
