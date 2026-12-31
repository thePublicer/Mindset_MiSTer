//============================================================================
//  1984 Mindset Personal Computer - Keyboard / Mouse / Joystick MCU Subsystem
//  Intel i8749 (MCS-48 @ 6.000 MHz) + PS/2 Keyboard/Mouse & Joystick Matrix
//
//  Matches MAME mindset.cpp:
//    - 11-row x 9-bit active-low keyboard matrix (K00-K10, bit 8 on T1)
//    - Mouse / Joystick selectable between Port A (!src[13]) and Port B (!src[15])
//        via mouse_port_a (0 = default: Mouse on B, Joystick on A; 1 = swapped)
//        Mouse: src[12]=axis 0:Y/1:X, src[11]=nibble, btns in [5:4]
//        Joystick: active-low [5:0]: Up, Down, Left, Right, B1, B2
//    - Bit-banged serial TX on P2[6] -> System MCU T0
//============================================================================

`default_nettype none

module mindset_kbd (
    input  logic        clk,
    input  logic        reset,
    input  logic        ce_6m,

    // 2 KB Keyboard MCU ROM loader (kbd_v3.0.bin)
    input  logic        rom_wr,
    input  logic [10:0] rom_addr,
    input  logic [7:0]  rom_wdata,

    // MiSTer HID inputs (from hps_io)
    input  logic [10:0] ps2_key,        // [10]=toggle, [9]=pressed, [8]=ext, [7:0]=Set2 scancode
    input  logic [24:0] ps2_mouse,      // [24]=toggle, [23:16]=dy, [15:8]=dx, [1:0]=R/L btns
    input  logic [15:0] joystick_0,     // [5:0]: B2, B1, Up, Down, Left, Right (active-high)
    input  logic        mouse_port_a,   // 0 = Mouse on Port B / Joy on A, 1 = Mouse on Port A / Joy on B

    // Serial output to System MCU T0
    output logic        kbd_tx,
    // Queued bytes in kbd_v3.0 send ring (RAM 0x20..0x33, R6/R7) for host mouse throttling
    output logic [4:0]  dbg_kbd_backlog
);

    // -------------------------------------------------------------------------
    // 11 x 9-bit Active-Low Keyboard Matrix (1 = released, 0 = pressed)
    // -------------------------------------------------------------------------
    logic [8:0] kbd_row [0:10];
    logic       ps2_key_prev;
    logic       key_pressed;
    logic [8:0] key_code;

    assign key_pressed = ps2_key[9];
    assign key_code    = ps2_key[8:0];

    // Track left/right alias keys cleanly for Control, Alt, Enter
    logic key_lctrl, key_rctrl;
    logic key_lalt,  key_ralt;
    logic key_enter, key_kp_enter;

    always_ff @(posedge clk) begin
        if (reset) begin
            for (int r = 0; r < 11; r++)
                kbd_row[r] <= 9'h1FF;
            ps2_key_prev <= 1'b0;
            key_lctrl    <= 1'b0;
            key_rctrl    <= 1'b0;
            key_lalt     <= 1'b0;
            key_ralt     <= 1'b0;
            key_enter    <= 1'b0;
            key_kp_enter <= 1'b0;
        end else begin
            // Combine alias keys into their shared Mindset matrix positions
            kbd_row[6][1] <= !(key_lctrl || key_rctrl);
            kbd_row[8][1] <= !(key_lalt  || key_ralt);
            kbd_row[7][5] <= !(key_enter || key_kp_enter);

            if (ps2_key[10] != ps2_key_prev) begin
                ps2_key_prev <= ps2_key[10];
                case (key_code)
                    // K00: 2..9
                    9'h01E: kbd_row[0][0] <= ~key_pressed; // 2
                    9'h026: kbd_row[0][1] <= ~key_pressed; // 3
                    9'h025: kbd_row[0][2] <= ~key_pressed; // 4
                    9'h02E: kbd_row[0][3] <= ~key_pressed; // 5
                    9'h036: kbd_row[0][4] <= ~key_pressed; // 6
                    9'h03D: kbd_row[0][5] <= ~key_pressed; // 7
                    9'h03E: kbd_row[0][6] <= ~key_pressed; // 8
                    9'h046: kbd_row[0][7] <= ~key_pressed; // 9

                    // K01: F9, F10, Start(LGUI), Pause, SysConfig(F11), Reset(F12), ESC, 1
                    9'h001: kbd_row[1][0] <= ~key_pressed; // F9
                    9'h009: kbd_row[1][1] <= ~key_pressed; // F10
                    9'h11F: kbd_row[1][2] <= ~key_pressed; // Start (Left Win/Super)
                    9'h177: kbd_row[1][3] <= ~key_pressed; // Pause
                    9'h078: kbd_row[1][4] <= ~key_pressed; // Sys config (F11)
                    9'h007: kbd_row[1][5] <= ~key_pressed; // Reset (F12)
                    9'h076: kbd_row[1][6] <= ~key_pressed; // ESC
                    9'h016: kbd_row[1][7] <= ~key_pressed; // 1

                    // K02: F1..F8
                    9'h005: kbd_row[2][0] <= ~key_pressed; // F1
                    9'h006: kbd_row[2][1] <= ~key_pressed; // F2
                    9'h004: kbd_row[2][2] <= ~key_pressed; // F3
                    9'h00C: kbd_row[2][3] <= ~key_pressed; // F4
                    9'h003: kbd_row[2][4] <= ~key_pressed; // F5
                    9'h00B: kbd_row[2][5] <= ~key_pressed; // F6
                    9'h083: kbd_row[2][6] <= ~key_pressed; // F7
                    9'h00A: kbd_row[2][7] <= ~key_pressed; // F8

                    // K03: 0, -, =, `, \, Insert, PgUp, Break(RGUI)
                    9'h045: kbd_row[3][0] <= ~key_pressed; // 0
                    9'h04E: kbd_row[3][1] <= ~key_pressed; // -
                    9'h055: kbd_row[3][2] <= ~key_pressed; // =
                    9'h00E: kbd_row[3][3] <= ~key_pressed; // ` ~
                    9'h05D: kbd_row[3][4] <= ~key_pressed; // \ |
                    9'h170: kbd_row[3][5] <= ~key_pressed; // Insert
                    9'h17D: kbd_row[3][6] <= ~key_pressed; // PgUp
                    9'h127: kbd_row[3][7] <= ~key_pressed; // Break (Right Win/Super)

                    // K04: Tab, Q..U
                    9'h00D: kbd_row[4][0] <= ~key_pressed; // Tab
                    9'h015: kbd_row[4][1] <= ~key_pressed; // Q
                    9'h01D: kbd_row[4][2] <= ~key_pressed; // W
                    9'h024: kbd_row[4][3] <= ~key_pressed; // E
                    9'h02D: kbd_row[4][4] <= ~key_pressed; // R
                    9'h02C: kbd_row[4][5] <= ~key_pressed; // T
                    9'h035: kbd_row[4][6] <= ~key_pressed; // Y
                    9'h03C: kbd_row[4][7] <= ~key_pressed; // U

                    // K05: I, O, P, [, ], Backspace, Del, PgDn, CapsLock(bit8)
                    9'h043: kbd_row[5][0] <= ~key_pressed; // I
                    9'h044: kbd_row[5][1] <= ~key_pressed; // O
                    9'h04D: kbd_row[5][2] <= ~key_pressed; // P
                    9'h054: kbd_row[5][3] <= ~key_pressed; // [
                    9'h05B: kbd_row[5][4] <= ~key_pressed; // ]
                    9'h066: kbd_row[5][5] <= ~key_pressed; // Backspace
                    9'h171: kbd_row[5][6] <= ~key_pressed; // Delete
                    9'h17A: kbd_row[5][7] <= ~key_pressed; // PgDn
                    9'h058: kbd_row[5][8] <= ~key_pressed; // Caps Lock

                    // K06: (unused), Control, A..H
                    9'h014: key_lctrl     <= key_pressed;  // Left Control
                    9'h114: key_rctrl     <= key_pressed;  // Right Control
                    9'h01C: kbd_row[6][2] <= ~key_pressed; // A
                    9'h01B: kbd_row[6][3] <= ~key_pressed; // S
                    9'h023: kbd_row[6][4] <= ~key_pressed; // D
                    9'h02B: kbd_row[6][5] <= ~key_pressed; // F
                    9'h034: kbd_row[6][6] <= ~key_pressed; // G
                    9'h033: kbd_row[6][7] <= ~key_pressed; // H

                    // K07: J, K, L, ;, ', Return, Home, Up
                    9'h03B: kbd_row[7][0] <= ~key_pressed; // J
                    9'h042: kbd_row[7][1] <= ~key_pressed; // K
                    9'h04B: kbd_row[7][2] <= ~key_pressed; // L
                    9'h04C: kbd_row[7][3] <= ~key_pressed; // ;
                    9'h052: kbd_row[7][4] <= ~key_pressed; // '
                    9'h05A: key_enter     <= key_pressed;  // Return
                    9'h15A: key_kp_enter  <= key_pressed;  // Keypad Enter
                    9'h16C: kbd_row[7][6] <= ~key_pressed; // Home
                    9'h175: kbd_row[7][7] <= ~key_pressed; // Up

                    // K08: End, Alt, LShift, Z..B
                    9'h169: kbd_row[8][0] <= ~key_pressed; // End
                    9'h011: key_lalt      <= key_pressed;  // Left Alt
                    9'h111: key_ralt      <= key_pressed;  // Right Alt
                    9'h012: kbd_row[8][2] <= ~key_pressed; // Left Shift
                    9'h01A: kbd_row[8][3] <= ~key_pressed; // Z
                    9'h022: kbd_row[8][4] <= ~key_pressed; // X
                    9'h021: kbd_row[8][5] <= ~key_pressed; // C
                    9'h02A: kbd_row[8][6] <= ~key_pressed; // V
                    9'h032: kbd_row[8][7] <= ~key_pressed; // B

                    // K09: N, M, ,, ., /, RShift, PrtScn, Left, ScrollLock(bit8)
                    9'h031: kbd_row[9][0] <= ~key_pressed; // N
                    9'h03A: kbd_row[9][1] <= ~key_pressed; // M
                    9'h041: kbd_row[9][2] <= ~key_pressed; // ,
                    9'h049: kbd_row[9][3] <= ~key_pressed; // .
                    9'h04A: kbd_row[9][4] <= ~key_pressed; // /
                    9'h059: kbd_row[9][5] <= ~key_pressed; // Right Shift
                    9'h17C: kbd_row[9][6] <= ~key_pressed; // Print Screen
                    9'h16B: kbd_row[9][7] <= ~key_pressed; // Left
                    9'h07E: kbd_row[9][8] <= ~key_pressed; // Scroll Lock

                    // K10: Down, Right, Space
                    9'h172: kbd_row[10][0] <= ~key_pressed; // Down
                    9'h174: kbd_row[10][1] <= ~key_pressed; // Right
                    9'h029: kbd_row[10][2] <= ~key_pressed; // Space

                    default: ;
                endcase
            end
        end
    end

    // -------------------------------------------------------------------------
    // Mouse Delta Accumulators & Buttons
    //   axis 0 = Y (screen-down positive = -ps2_mouse[23:16])
    //   axis 1 = X (right positive = +ps2_mouse[15:8])
    // -------------------------------------------------------------------------
    logic [7:0] mouse_cnt_y;
    logic [7:0] mouse_cnt_x;
    logic       mouse_btn_l;
    logic       mouse_btn_r;
    logic       mouse_stb_prev;

    /* verilator lint_off UNUSEDSIGNAL */
    logic [7:0] kbd_p1;
    logic [7:0] kbd_p2;
    logic [7:0] kbd_bus_out;
    logic       kbd_p1_wr;
    logic       kbd_p2_wr;
    logic       kbd_bus_rd;
    logic [7:0]  kbd_host_rdata;
    logic [11:0] kbd_dbg_pc;
    logic [7:0]  kbd_dbg_a;
    logic [15:0] unused_joy_hi;
    logic [5:0]  unused_mouse_flags;
    /* verilator lint_on UNUSEDSIGNAL */

    assign unused_joy_hi      = joystick_0;
    assign unused_mouse_flags = ps2_mouse[7:2];

    logic [15:0] scan_src;
    logic        mouse_sel, joy_sel;
    assign scan_src  = {kbd_p2, kbd_p1};
    assign mouse_sel = mouse_port_a ? !scan_src[13] : !scan_src[15];
    assign joy_sel   = mouse_port_a ? !scan_src[15] : !scan_src[13];

    always_ff @(posedge clk) begin
        if (reset) begin
            mouse_cnt_y    <= 8'h00;
            mouse_cnt_x    <= 8'h00;
            mouse_btn_l    <= 1'b0;
            mouse_btn_r    <= 1'b0;
            mouse_stb_prev <= 1'b0;
        end else begin
            logic [7:0] next_y, next_x;
            next_y = mouse_cnt_y;
            next_x = mouse_cnt_x;

            // Clear the read nibble on INS A, BUS while mouse is selected
            if (kbd_bus_rd && mouse_sel) begin
                if (scan_src[12]) begin
                    if (scan_src[11]) next_x[3:0] = 4'h0;
                    else              next_x[7:4] = 4'h0;
                end else begin
                    if (scan_src[11]) next_y[3:0] = 4'h0;
                    else              next_y[7:4] = 4'h0;
                end
            end

            // Accumulate incoming PS/2 mouse packet
            if (ps2_mouse[24] != mouse_stb_prev) begin
                mouse_stb_prev <= ps2_mouse[24];
                mouse_btn_l    <= ps2_mouse[0];
                mouse_btn_r    <= ps2_mouse[1];
                next_x         = next_x + ps2_mouse[15:8];
                next_y         = next_y - ps2_mouse[23:16];
            end

            mouse_cnt_y <= next_y;
            mouse_cnt_x <= next_x;
        end
    end

    // -------------------------------------------------------------------------
    // Combinational Key / Mouse / Joystick Matrix Scanner (MAME keyscan())
    // -------------------------------------------------------------------------
    logic [8:0] scan_res;
    always_comb begin
        logic [3:0] mouse_nib;
        logic [8:0] mouse_word;
        logic [8:0] joy_word;

        scan_res   = 9'h1FF;
        mouse_nib  = 4'hF;
        mouse_word = 9'h1FF;
        joy_word   = 9'h1FF;
        for (int i = 0; i < 11; i++) begin
            if (!scan_src[i])
                scan_res = scan_res & kbd_row[i];
        end

        if (mouse_sel) begin
            if (scan_src[12])
                mouse_nib = scan_src[11] ? mouse_cnt_x[3:0] : mouse_cnt_x[7:4];
            else
                mouse_nib = scan_src[11] ? mouse_cnt_y[3:0] : mouse_cnt_y[7:4];
            mouse_word = {3'b111, ~mouse_btn_r, ~mouse_btn_l, mouse_nib};
            scan_res   = scan_res & mouse_word;
        end

        if (joy_sel) begin
            // MiSTer joystick_0: [0]=Right, [1]=Left, [2]=Down, [3]=Up, [4]=B1, [5]=B2
            // Mindset JOYSTICK:  [0]=Up, [1]=Down, [2]=Left, [3]=Right, [4]=B1, [5]=B2 (active-low)
            joy_word = {
                3'b111,
                ~joystick_0[5],
                ~joystick_0[4],
                ~joystick_0[0],
                ~joystick_0[1],
                ~joystick_0[2],
                ~joystick_0[3]
            };
            scan_res = scan_res & joy_word;
        end
    end

    // -------------------------------------------------------------------------
    // Intel i8749 Keyboard MCU (@ 6.000 MHz)
    // -------------------------------------------------------------------------
    /* verilator lint_off UNUSEDSIGNAL */
    logic [7:0]  kbd_ext_ram_rdata;
    /* verilator lint_on UNUSEDSIGNAL */
    logic [7:0]  kbd_r6, kbd_r7;

    mcs48_upi41 #(
        .IS_UPI41(0)
    ) kbd_mcu (
        .clk          (clk),
        .reset        (reset),
        .ce           (ce_6m),
        .rom_wr       (rom_wr),
        .rom_addr     (rom_addr),
        .rom_wdata    (rom_wdata),
        .p1_in        (8'hFF),
        .p1_out       (kbd_p1),
        .p1_wr_pulse  (kbd_p1_wr),
        .p2_in        (8'hFF),
        .p2_out       (kbd_p2),
        .p2_wr_pulse  (kbd_p2_wr),
        .bus_in       (scan_res[7:0]),
        .bus_out      (kbd_bus_out),
        .bus_rd_pulse (kbd_bus_rd),
        .t0_in        (1'b0),
        .t1_in        (scan_res[8]),
        .irq_in       (1'b0),
        .host_rd      (1'b0),
        .host_wr      (1'b0),
        .host_a0      (1'b0),
        .host_wdata   (8'h00),
        .host_rdata   (kbd_host_rdata),
        .ext_ram_wr   (1'b0),
        .ext_ram_addr (7'd0),
        .ext_ram_wdata(8'd0),
        .ext_ram_raddr(7'd0),
        .ext_ram_rdata(kbd_ext_ram_rdata),
        .dbg_pc       (kbd_dbg_pc),
        .dbg_a        (kbd_dbg_a),
        .dbg_r6       (kbd_r6),
        .dbg_r7       (kbd_r7)
    );

    // kbd_v3.0 keeps its 20-byte send ring at RAM 0x20..0x33 (R6=read, R7=write)
    always_comb begin
        if ((kbd_r6 >= 8'h20) && (kbd_r6 <= 8'h33) &&
            (kbd_r7 >= 8'h20) && (kbd_r7 <= 8'h33)) begin
            if (kbd_r7 >= kbd_r6)
                dbg_kbd_backlog = kbd_r7[4:0] - kbd_r6[4:0];
            else
                dbg_kbd_backlog = 5'd20 + kbd_r7[4:0] - kbd_r6[4:0];
        end else begin
            dbg_kbd_backlog = 5'd0;
        end
    end

    assign kbd_tx = kbd_p2[6];

endmodule
