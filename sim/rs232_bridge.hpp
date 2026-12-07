//============================================================================
//  1984 Mindset Personal Computer - Verilator RS-232 Serial Bridge
//  Supports:
//    - Idle (disconnected)
//    - External wire loopback (--rs232-loopback: TXD->RXD, RTS->CTS, DTR->DSR)
//    - Non-blocking TCP server (--rs232-tcp <port>, 8N1 @ --rs232-baud)
//  Cross-platform: POSIX sockets (Linux/macOS) + Winsock2 (Windows MSYS2)
//============================================================================

#pragma once

#include <cstdint>
#include <cstdio>
#include <cstring>
#include <deque>
#include <iostream>

#ifdef _WIN32
#  ifndef WIN32_LEAN_AND_MEAN
#    define WIN32_LEAN_AND_MEAN
#  endif
#  include <winsock2.h>
#  include <ws2tcpip.h>
#else
#  include <arpa/inet.h>
#  include <cerrno>
#  include <fcntl.h>
#  include <netinet/in.h>
#  include <netinet/tcp.h>
#  include <sys/socket.h>
#  include <unistd.h>
#endif

namespace mindset_rs232 {

class Rs232Bridge {
public:
    enum class Mode {
        IDLE = 0,
        LOOPBACK = 1,
        TCP = 2
    };

    Rs232Bridge() = default;
    ~Rs232Bridge() { shutdown(); }

    Rs232Bridge(const Rs232Bridge &) = delete;
    Rs232Bridge &operator=(const Rs232Bridge &) = delete;

    bool init(Mode mode, int tcp_port, int baud_rate, bool log_bytes) {
        mode_ = mode;
        log_bytes_ = log_bytes;
        baud_rate_ = (baud_rate > 0) ? baud_rate : 9600;
        // Exact clk_sys = 315,000,000 / 11 Hz (~28,636,363.6 Hz)
        bit_clks_ = static_cast<uint32_t>(315000000ULL / (11ULL * static_cast<uint64_t>(baud_rate_)));
        if (bit_clks_ < 16U) bit_clks_ = 16U;

        if (mode_ == Mode::LOOPBACK) {
            std::printf("RS-232 bridge: external wire loopback enabled (TXD->RXD, RTS->CTS, DTR->DSR)\n");
            return true;
        }
        if (mode_ != Mode::TCP) {
            return true;
        }

#ifdef _WIN32
        WSADATA wsa{};
        if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0) {
            std::cerr << "Error: WSAStartup failed for --rs232-tcp\n";
            return false;
        }
        wsa_started_ = true;
#endif
        listen_fd_ = ::socket(AF_INET, SOCK_STREAM, 0);
        if (listen_fd_ == kInvalidSock) {
            std::cerr << "Error: cannot create TCP socket for --rs232-tcp\n";
            shutdown();
            return false;
        }

        int opt = 1;
        ::setsockopt(listen_fd_, SOL_SOCKET, SO_REUSEADDR, reinterpret_cast<const char *>(&opt), sizeof(opt));
        set_nonblocking(listen_fd_);

        sockaddr_in addr{};
        addr.sin_family = AF_INET;
        addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
        addr.sin_port = htons(static_cast<uint16_t>(tcp_port));
        if (::bind(listen_fd_, reinterpret_cast<sockaddr *>(&addr), sizeof(addr)) != 0) {
            std::cerr << "Error: cannot bind 127.0.0.1:" << tcp_port << " for --rs232-tcp\n";
            shutdown();
            return false;
        }
        if (::listen(listen_fd_, 1) != 0) {
            std::cerr << "Error: listen() failed for --rs232-tcp\n";
            shutdown();
            return false;
        }
        std::printf("RS-232 TCP bridge listening on 127.0.0.1:%d (%d baud 8N1)\n", tcp_port, baud_rate_);
        return true;
    }

    void shutdown() {
        close_sock(client_fd_);
        close_sock(listen_fd_);
#ifdef _WIN32
        if (wsa_started_) {
            WSACleanup();
            wsa_started_ = false;
        }
#endif
    }

    // Call periodically (e.g., every 4096 clk_sys cycles) to accept/read/write TCP socket
    void poll_network() {
        if (mode_ != Mode::TCP || listen_fd_ == kInvalidSock) return;

        if (client_fd_ == kInvalidSock) {
            SockType c = ::accept(listen_fd_, nullptr, nullptr);
            if (c != kInvalidSock) {
                set_nonblocking(c);
                int one = 1;
                ::setsockopt(c, IPPROTO_TCP, TCP_NODELAY, reinterpret_cast<const char *>(&one), sizeof(one));
#ifdef SO_NOSIGPIPE
                ::setsockopt(c, SOL_SOCKET, SO_NOSIGPIPE, reinterpret_cast<const char *>(&one), sizeof(one));
#endif
                client_fd_ = c;
                std::printf("RS-232 TCP client connected.\n");
            }
        }

        if (client_fd_ != kInvalidSock) {
            // Read incoming bytes from host TCP -> queue for Mindset RXD
            if (host_to_dut_.size() < 4096) {
                uint8_t buf[256];
                int n = static_cast<int>(::recv(client_fd_, reinterpret_cast<char *>(buf), sizeof(buf), 0));
                if (n > 0) {
                    for (int i = 0; i < n; ++i) {
                        host_to_dut_.push_back(buf[i]);
                    }
                } else if (n == 0) {
                    std::printf("RS-232 TCP client disconnected.\n");
                    close_sock(client_fd_);
                } else if (!would_block()) {
                    std::printf("RS-232 TCP client error; closing.\n");
                    close_sock(client_fd_);
                }
            }

            // Flush outgoing bytes deserialized from Mindset TXD -> host TCP
            if (client_fd_ != kInvalidSock && !dut_to_host_.empty()) {
                uint8_t buf[256];
                size_t cnt = 0;
                while (cnt < sizeof(buf) && !dut_to_host_.empty()) {
                    buf[cnt++] = dut_to_host_.front();
                    dut_to_host_.pop_front();
                }
#ifdef MSG_NOSIGNAL
                constexpr int send_flags = MSG_NOSIGNAL;
#else
                constexpr int send_flags = 0;
#endif
                int sent = static_cast<int>(::send(client_fd_, reinterpret_cast<const char *>(buf),
                                                   static_cast<int>(cnt), send_flags));
                if (sent < 0 && !would_block()) {
                    close_sock(client_fd_);
                }
            }
        }
    }

    // Call every clk_sys tick; returns {rxd, cts, dsr}
    inline void tick(uint8_t dut_txd, uint8_t dut_rts, uint8_t dut_dtr,
                     uint8_t &dut_rxd, uint8_t &dut_cts, uint8_t &dut_dsr) {
        if (mode_ == Mode::LOOPBACK) {
            dut_rxd = dut_txd ? 1 : 0;
            dut_cts = dut_rts ? 1 : 0;
            dut_dsr = dut_dtr ? 1 : 0;
            if (log_bytes_) {
                sample_dut_tx(dut_txd);
            }
            return;
        }
        if (mode_ != Mode::TCP) {
            dut_rxd = 1;
            dut_cts = 0;
            dut_dsr = 0;
            if (log_bytes_) {
                sample_dut_tx(dut_txd);
            }
            return;
        }

        // Deserialize Mindset TXD -> dut_to_host_
        sample_dut_tx(dut_txd);

        // Serialize host_to_dut_ -> Mindset RXD (8N1)
        if (!rx_active_) {
            dut_rxd = 1;
            if (!host_to_dut_.empty()) {
                uint8_t b = host_to_dut_.front();
                host_to_dut_.pop_front();
                if (log_bytes_) {
                    log_byte("RX<-HOST", b);
                }
                // Frame: start(0) + 8 data bits LSB-first + stop(1)
                rx_shift_ = static_cast<uint16_t>((1U << 9) | (static_cast<uint16_t>(b) << 1) | 0U);
                rx_bits_left_ = 10;
                rx_cnt_ = bit_clks_;
                rx_active_ = true;
                dut_rxd = 0;
            }
        } else {
            dut_rxd = static_cast<uint8_t>(rx_shift_ & 1U);
            if (--rx_cnt_ == 0) {
                rx_shift_ >>= 1;
                if (--rx_bits_left_ == 0) {
                    rx_active_ = false;
                    dut_rxd = 1;
                } else {
                    rx_cnt_ = bit_clks_;
                    dut_rxd = static_cast<uint8_t>(rx_shift_ & 1U);
                }
            }
        }

        const uint8_t connected = (client_fd_ != kInvalidSock) ? 1 : 0;
        dut_cts = connected;
        dut_dsr = connected;
    }

private:
#ifdef _WIN32
    using SockType = SOCKET;
    static constexpr SockType kInvalidSock = INVALID_SOCKET;
#else
    using SockType = int;
    static constexpr SockType kInvalidSock = -1;
#endif

    static void set_nonblocking(SockType s) {
#ifdef _WIN32
        u_long nb = 1;
        ioctlsocket(s, FIONBIO, &nb);
#else
        int flags = ::fcntl(s, F_GETFL, 0);
        if (flags >= 0) ::fcntl(s, F_SETFL, flags | O_NONBLOCK);
#endif
    }

    static bool would_block() {
#ifdef _WIN32
        int e = WSAGetLastError();
        return (e == WSAEWOULDBLOCK || e == WSAEINPROGRESS);
#else
        return (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR);
#endif
    }

    static void close_sock(SockType &s) {
        if (s != kInvalidSock) {
#ifdef _WIN32
            ::closesocket(s);
#else
            ::close(s);
#endif
            s = kInvalidSock;
        }
    }

    static void log_byte(const char *dir, uint8_t b) {
        if (b >= 0x20 && b < 0x7F)
            std::printf("RS-232 %s: 0x%02X '%c'\n", dir, b, static_cast<char>(b));
        else
            std::printf("RS-232 %s: 0x%02X\n", dir, b);
    }

    inline void sample_dut_tx(uint8_t txd) {
        if (!tx_active_) {
            if (prev_txd_ && !txd) {
                // Falling edge of start bit; sample mid-bit of D0 after 1.5 bit times
                tx_active_ = true;
                tx_bit_idx_ = 0;
                tx_shift_ = 0;
                tx_cnt_ = bit_clks_ + (bit_clks_ / 2U);
            }
        } else {
            if (--tx_cnt_ == 0) {
                if (tx_bit_idx_ < 8) {
                    if (txd) tx_shift_ |= static_cast<uint8_t>(1U << tx_bit_idx_);
                    tx_bit_idx_++;
                    tx_cnt_ = bit_clks_;
                } else {
                    // Stop bit reached
                    tx_active_ = false;
                    if (log_bytes_) {
                        log_byte("TX->HOST", tx_shift_);
                    }
                    if (mode_ == Mode::TCP && client_fd_ != kInvalidSock && dut_to_host_.size() < 4096) {
                        dut_to_host_.push_back(tx_shift_);
                    }
                }
            }
        }
        prev_txd_ = (txd != 0);
    }

    Mode mode_ = Mode::IDLE;
    bool log_bytes_ = false;
    int baud_rate_ = 9600;
    uint32_t bit_clks_ = 2983;

    SockType listen_fd_ = kInvalidSock;
    SockType client_fd_ = kInvalidSock;
#ifdef _WIN32
    bool wsa_started_ = false;
#endif

    std::deque<uint8_t> host_to_dut_;
    std::deque<uint8_t> dut_to_host_;

    // Host -> DUT RX serializer
    bool rx_active_ = false;
    uint16_t rx_shift_ = 0x3FF;
    int rx_bits_left_ = 0;
    uint32_t rx_cnt_ = 0;

    // DUT -> Host TX deserializer
    bool prev_txd_ = true;
    bool tx_active_ = false;
    int tx_bit_idx_ = 0;
    uint8_t tx_shift_ = 0;
    uint32_t tx_cnt_ = 0;
};

} // namespace mindset_rs232
