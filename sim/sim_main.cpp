//============================================================================
//  1984 Mindset Personal Computer - Verilator C++ Simulation Harness
//  Supports:
//    --bios <file>             Load 32/64 KB flat BIOS or 38/70 KB boot.rom
//    --rom-lo <lo> --rom-hi <hi> Load interleaved 16/32 KB lo/hi BIOS ROMs
//    --mindset2 | --m1001      Force Mindset II (512K RAM/128K VRAM) or M1001 (256K/32K)
//    --ram-kb <256|512>        Override System RAM size (default: auto by BIOS)
//    --vram-kb <32|128>        Override Video RAM size (default: auto by BIOS)
//    --cycles <N>              Run up to N clock cycles (default: 100000)
//    --frames <N>              Stop after N completed video frames
//    --stop-on-hlt             Stop as soon as CPU executes HLT
//    --screenshot <out.png>    Write last captured 752x480 frame as PNG
//    --record <out.avi|mp4>    Record video (752x480 @ 59.94fps) + stereo PCM audio
//    --composite               Apply NTSC composite artifact/gamma preview filter
//    --ntsc-hue <deg>          NTSC chroma hue offset in degrees (default: 0)
//    --wav <out.wav>           Record stereo 16-bit PCM audio to WAV file
//    --beeper-hz <Hz>          On-board P2.5 buzzer pitch (default: 2400, 0=mute)
//    --mouse-port <a|b>        Select Mindset mouse port (default: b, Joy on a)
//    --trace <out.vcd>         Write VCD waveform trace
//    --log-io                  Print I/O port writes/reads to stdout
//    --log-snd                 Print Sound i8042 MCU (0x82A0/0x8080) I/O traffic
//============================================================================

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <fstream>
#include <iostream>
#include <string>
#include <vector>

#ifdef USE_LIBPNG
#include <png.h>
#endif
#include "Vmindset_top.h"
#include "ntsc_composite.hpp"
#include "rs232_bridge.hpp"
#include "video_recorder.hpp"
#include "verilated.h"
#ifdef USE_TRACE
#include "verilated_vcd_c.h"
#endif
#ifdef USE_SDL2
#include "sdl_frontend.hpp"
#endif

static uint64_t g_sim_time = 0;
double sc_time_stamp() { return static_cast<double>(g_sim_time); }

namespace {

constexpr int FRAME_W = 752;
constexpr int FRAME_H = 480;

uint8_t to_bcd(int v) {
    if (v < 0) v = 0;
    if (v > 99) v = 99;
    return static_cast<uint8_t>(((v / 10) << 4) | (v % 10));
}

void fill_host_rtc(uint32_t &w0, uint32_t &w1, uint32_t &w2, bool toggle) {
    std::time_t now = std::time(nullptr);
    std::tm *lt = std::localtime(&now);
    if (!lt) {
        w0 = 0;
        w1 = 0;
        w2 = 0;
        return;
    }
    uint8_t sec  = to_bcd(lt->tm_sec % 60);
    uint8_t min  = to_bcd(lt->tm_min % 60);
    uint8_t hour = to_bcd(lt->tm_hour % 24);
    uint8_t day  = to_bcd(lt->tm_mday);
    uint8_t mon  = to_bcd(lt->tm_mon + 1);
    uint8_t year = to_bcd(lt->tm_year % 100);
    uint8_t dow  = static_cast<uint8_t>(lt->tm_wday & 7); // 0=Sun..6=Sat (MiSTer hps_io)
    w0 = static_cast<uint32_t>(sec)
       | (static_cast<uint32_t>(min) << 8)
       | (static_cast<uint32_t>(hour) << 16)
       | (static_cast<uint32_t>(day) << 24);
    w1 = static_cast<uint32_t>(mon)
       | (static_cast<uint32_t>(year) << 8)
       | (static_cast<uint32_t>(dow) << 16);
    w2 = toggle ? 1U : 0U;
}

bool read_file(const std::string &path, std::vector<uint8_t> &out) {
    std::ifstream f(path, std::ios::binary | std::ios::ate);
    if (!f) {
        std::cerr << "Error: cannot open file: " << path << "\n";
        return false;
    }
    std::streamsize sz = f.tellg();
    f.seekg(0, std::ios::beg);
    out.resize(static_cast<size_t>(sz));
    if (sz > 0 && !f.read(reinterpret_cast<char *>(out.data()), sz)) {
        std::cerr << "Error: failed reading file: " << path << "\n";
        return false;
    }
    return true;
}

bool read_concat_files(const std::string &csv, std::vector<uint8_t> &out) {
    out.clear();
    size_t start = 0;
    while (start <= csv.size()) {
        size_t comma = csv.find(',', start);
        std::string part = (comma == std::string::npos) ? csv.substr(start) : csv.substr(start, comma - start);
        if (!part.empty()) {
            std::vector<uint8_t> tmp;
            if (!read_file(part, tmp)) return false;
            out.insert(out.end(), tmp.begin(), tmp.end());
        }
        if (comma == std::string::npos) break;
        start = comma + 1;
    }
    return !out.empty();
}

const char *describe_floppy_geom(size_t sz) {
    if ((sz & 511ULL) == 16ULL) return "mixed sectors (MINDIMD1)";
    switch (sz) {
        case 163840:  return "40x1x8 (160 KB SS)";
        case 184320:  return "40x1x9 (180 KB SS)";
        case 161792:
        case 166400:
        case 171008:
        case 175616:
        case 180224:
        case 184832:
        case 189440:  return "40x1x9 + Track 0: 10s (Vyper SS)";
        case 204800:  return "40x1x10 (200 KB SS)";
        case 327680:  return "40x2x8 (320 KB DS)";
        case 368640:  return "40x2x9 (360 KB DS)";
        case 369664:  return "40x2x9 + Track 40 key R=0x90 (360 KB DS protected)";
        case 737280:  return "80x2x9 (720 KB DS)";
        case 1228800: return "80x2x15 (1.2 MB DS)";
        case 1474560: return "80x2x18 (1.44 MB DS)";
        default:      return (sz < 262144) ? "40x1x9 (auto SS)" : "40x2x9 (auto DS)";
    }
}

bool decode_imd_to_raw(const std::vector<uint8_t> &imd, std::vector<uint8_t> &raw) {
    if (imd.size() < 5 || imd[0] != 'I' || imd[1] != 'M' || imd[2] != 'D' || imd[3] != ' ')
        return false;

    size_t pos = 0;
    while (pos < imd.size() && imd[pos] != 0x1A) pos++;
    if (pos >= imd.size()) return false;
    pos++; // skip 0x1A terminator

    struct SectorRec {
        uint8_t phys_cyl, phys_head;
        uint8_t id_c, id_h, id_r, id_n;
        std::vector<uint8_t> data;
    };
    std::vector<SectorRec> sectors;
    int max_data_cyl = 0, max_any_cyl = 0, max_head = 0, max_any_head = 0;
    int trk0_spt = 0, other_spt = 0;
    bool has_trk40_key = false;

    while (pos + 5 <= imd.size()) {
        uint8_t cyl       = imd[pos + 1];
        uint8_t head_byte = imd[pos + 2];
        uint8_t nsec      = imd[pos + 3];
        uint8_t ssize     = imd[pos + 4];
        pos += 5;

        uint8_t head = head_byte & 0x3F;
        bool has_cmap = (head_byte & 0x80) != 0;
        bool has_hmap = (head_byte & 0x40) != 0;
        size_t sec_bytes = (ssize <= 6) ? (128ULL << ssize) : 512ULL;

        if (pos + nsec > imd.size()) break;
        std::vector<uint8_t> smap(imd.begin() + static_cast<ptrdiff_t>(pos),
                                  imd.begin() + static_cast<ptrdiff_t>(pos + nsec));
        pos += nsec;
        std::vector<uint8_t> cmap, hmap;
        if (has_cmap) {
            if (pos + nsec > imd.size()) break;
            cmap.assign(imd.begin() + static_cast<ptrdiff_t>(pos),
                        imd.begin() + static_cast<ptrdiff_t>(pos + nsec));
            pos += nsec;
        }
        if (has_hmap) {
            if (pos + nsec > imd.size()) break;
            hmap.assign(imd.begin() + static_cast<ptrdiff_t>(pos),
                        imd.begin() + static_cast<ptrdiff_t>(pos + nsec));
            pos += nsec;
        }

        if (nsec > 0 && cyl > max_any_cyl) max_any_cyl = cyl;
        if (nsec > 0 && head > max_any_head) max_any_head = head;
        if (nsec >= 8 && cyl > max_data_cyl) max_data_cyl = cyl;
        if (nsec >= 8 && head > max_head) max_head = head;
        if (cyl == 0 && head == 0) {
            if (nsec > trk0_spt) trk0_spt = nsec;
        } else if (nsec >= 8) {
            if (nsec > other_spt) other_spt = nsec;
        }
        // Mindset GW-BASIC master diskette copy-protection track: C=40, H=0..1, 1 sector R=0x90 (512 B)
        if (cyl == 40 && head < 2 && nsec == 1 && smap[0] == 0x90 && sec_bytes == 512ULL) {
            has_trk40_key = true;
        }

        for (uint8_t i = 0; i < nsec && pos < imd.size(); ++i) {
            uint8_t stype = imd[pos++];
            std::vector<uint8_t> buf(sec_bytes, 0x00);
            if (stype == 0) {
                // unavailable sector
            } else if (stype == 1 || stype == 3 || stype == 5 || stype == 7) {
                if (pos + sec_bytes > imd.size()) break;
                buf.assign(imd.begin() + static_cast<ptrdiff_t>(pos),
                           imd.begin() + static_cast<ptrdiff_t>(pos + sec_bytes));
                pos += sec_bytes;
            } else if (stype == 2 || stype == 4 || stype == 6 || stype == 8) {
                if (pos >= imd.size()) break;
                uint8_t fill = imd[pos++];
                buf.assign(sec_bytes, fill);
            } else {
                break;
            }
            uint8_t id_c = has_cmap ? cmap[i] : cyl;
            uint8_t id_h = has_hmap ? hmap[i] : head;
            sectors.push_back({cyl, head, id_c, id_h, smap[i], ssize, std::move(buf)});
        }
    }

    // 40-track 5.25" dumps often include over-dumped or copy-protection tracks at cyl 40..42
    // (e.g. GWB1.IMD has Track 40 R=0x90 key sectors); only treat >=44 data cyls as 80-track.
    int cyls  = (max_data_cyl >= 44) ? 80 : 40;
    int heads = (max_head > 0) ? 2 : 1;
    bool vyper_t0_10 = (heads == 1 && trk0_spt == 10 && other_spt == 9);
    int spt = vyper_t0_10 ? 9 : ((other_spt > 0) ? other_spt : ((trk0_spt > 0) ? trk0_spt : 9));
    bool trk40_key_360k = (cyls == 40 && heads == 2 && spt == 9 && has_trk40_key);

    // Check whether every sector fits the flat 512-byte layout (DOS, Vyper, Chess 7.0, GW-BASIC).
    // If any sector has a non-512B size (N!=2), mismatched ID C/H, or out-of-range sector ID
    // (e.g. Flight Simulator 2.1/2.12 1024-byte sectors R=101..105), pack into MINDIMD1 container.
    bool needs_mixed = false;
    for (const auto &s : sectors) {
        if (trk40_key_360k && s.phys_cyl == 40 && s.phys_head < 2 && s.id_r == 0x90 &&
            s.id_n == 2 && s.id_c == s.phys_cyl && s.id_h == s.phys_head) {
            continue;
        }
        if (s.phys_cyl >= cyls || s.phys_head >= heads) continue; // ignore over-dumped empty/extra tracks
        if (s.id_n != 2 || s.id_c != s.phys_cyl || s.id_h != s.phys_head) {
            needs_mixed = true;
            break;
        }
        uint8_t sec_id = s.id_r;
        if ((sec_id & 0x80) && (sec_id & 0x7F) >= 1 && (sec_id & 0x7F) <= spt)
            sec_id &= 0x7F;
        size_t max_track_secs = (vyper_t0_10 && s.phys_cyl == 0 && s.phys_head == 0) ? 10ULL : static_cast<size_t>(spt);
        bool ok_vyper12 = (vyper_t0_10 && s.phys_cyl == 0 && s.phys_head == 0 && s.id_r == 12);
        if (!ok_vyper12 && (sec_id == 0 || static_cast<size_t>(sec_id) > max_track_secs)) {
            needs_mixed = true;
            break;
        }
    }

    if (needs_mixed) {
        // Pack into 512-byte-aligned MINDIMD1 mixed-sector container:
        //   LBA 0: Header ("MINDIMD1", cyls, heads, num_tracks)
        //   LBA 1..num_tracks: 1 x 512B track directory per physical track (up to 63 x 8B entries)
        //   LBA (1+num_tracks)..: 512B-aligned sector payloads (1 blk for N<=2, 2 blks for N==3)
        //   + 16-byte trailer ("MINDIMD1"...) so img_size[8:0] == 16 uniquely identifies MINDIMD1.
        int m_cyls  = std::max(40, max_any_cyl + 1);
        int m_heads = (max_any_head > 0) ? 2 : 1;
        if (m_cyls > 84) m_cyls = 84;
        size_t num_tracks = static_cast<size_t>(m_cyls) * static_cast<size_t>(m_heads);

        std::vector<std::vector<const SectorRec *>> by_track(num_tracks);
        for (const auto &s : sectors) {
            if (s.phys_cyl < m_cyls && s.phys_head < m_heads && s.id_n <= 3) {
                size_t ti = static_cast<size_t>(s.phys_cyl) * static_cast<size_t>(m_heads) +
                            static_cast<size_t>(s.phys_head);
                if (by_track[ti].size() < 63U)
                    by_track[ti].push_back(&s);
            }
        }

        size_t data_lba = 1ULL + num_tracks;
        size_t total_data_blks = 0;
        for (const auto &tv : by_track)
            for (const SectorRec *sp : tv)
                total_data_blks += (sp->id_n == 3) ? 2ULL : 1ULL;

        size_t total_blks = data_lba + total_data_blks;
        raw.assign(total_blks * 512ULL + 16ULL, 0x00);

        // LBA 0 Header
        static const char kMagic[8] = {'M','I','N','D','I','M','D','1'};
        std::copy_n(kMagic, 8, raw.begin());
        raw[8]  = static_cast<uint8_t>(m_cyls);
        raw[9]  = static_cast<uint8_t>(m_heads);
        raw[10] = static_cast<uint8_t>(num_tracks & 0xFFU);
        raw[11] = static_cast<uint8_t>((num_tracks >> 8) & 0xFFU);

        // Track directories + sector payloads
        size_t cur_lba = data_lba;
        for (size_t ti = 0; ti < num_tracks; ++ti) {
            uint8_t *dir = &raw[(1ULL + ti) * 512ULL];
            dir[0] = static_cast<uint8_t>(by_track[ti].size());
            for (size_t i = 0; i < by_track[ti].size(); ++i) {
                const SectorRec *sp = by_track[ti][i];
                uint8_t *ent = dir + 8ULL + i * 8ULL;
                ent[0] = sp->id_c;
                ent[1] = sp->id_h;
                ent[2] = sp->id_r;
                ent[3] = sp->id_n;
                ent[4] = static_cast<uint8_t>(cur_lba & 0xFFU);
                ent[5] = static_cast<uint8_t>((cur_lba >> 8) & 0xFFU);
                size_t blks = (sp->id_n == 3) ? 2ULL : 1ULL;
                size_t copy_n = std::min<size_t>(sp->data.size(), blks * 512ULL);
                std::copy_n(sp->data.begin(), copy_n, raw.begin() + static_cast<ptrdiff_t>(cur_lba * 512ULL));
                cur_lba += blks;
            }
        }

        // 16-byte trailer (img_size % 512 == 16)
        std::copy_n(kMagic, 8, raw.begin() + static_cast<ptrdiff_t>(total_blks * 512ULL));
        raw[total_blks * 512ULL + 8] = static_cast<uint8_t>(m_cyls);
        raw[total_blks * 512ULL + 9] = static_cast<uint8_t>(m_heads);
        return true;
    }

    size_t total_secs = static_cast<size_t>(cyls) * static_cast<size_t>(heads) * static_cast<size_t>(spt)
                        + (vyper_t0_10 ? 1ULL : 0ULL)
                        + (trk40_key_360k ? 2ULL : 0ULL);
    raw.assign(total_secs * 512ULL, 0xF6);

    for (const auto &s : sectors) {
        if (trk40_key_360k && s.phys_cyl == 40 && s.phys_head < 2 && s.id_r == 0x90) {
            size_t dst = (720ULL + static_cast<size_t>(s.phys_head)) * 512ULL;
            if (dst < raw.size()) {
                size_t n = std::min<size_t>(512ULL, std::min(s.data.size(), raw.size() - dst));
                std::copy_n(s.data.begin(), n, raw.begin() + static_cast<ptrdiff_t>(dst));
            }
            continue;
        }
        if (s.id_r == 0 || s.phys_cyl >= cyls || s.phys_head >= heads) continue;
        size_t track_idx = static_cast<size_t>(s.phys_cyl) * static_cast<size_t>(heads) + static_cast<size_t>(s.phys_head);
        uint8_t sec_id = s.id_r;
        // High-bit copy-protection sector IDs (e.g. Odesta Chess 7.0 Track 0: 0x82, 0x83 -> slots 2, 3)
        if ((sec_id & 0x80) && (sec_id & 0x7F) >= 1 && (sec_id & 0x7F) <= spt)
            sec_id &= 0x7F;
        size_t max_track_secs = (vyper_t0_10 && track_idx == 0) ? 10ULL : static_cast<size_t>(spt);
        size_t sec_ofs = (vyper_t0_10 && track_idx == 0 && s.id_r == 12)
                         ? 9ULL
                         : static_cast<size_t>(sec_id - 1);
        if (sec_ofs >= max_track_secs) continue;
        size_t lba = track_idx * static_cast<size_t>(spt) + sec_ofs;
        if (vyper_t0_10 && track_idx > 0) lba += 1;
        size_t dst = lba * 512ULL;
        if (dst < raw.size()) {
            size_t n = std::min<size_t>(512ULL, std::min(s.data.size(), raw.size() - dst));
            std::copy_n(s.data.begin(), n, raw.begin() + static_cast<ptrdiff_t>(dst));
        }
    }
    return true;
}

// Dave Dunfield's IMDU /B converts CHESS.IMD to raw 160 KB CHESS.IMG by sorting
// Track 0 sectors numerically by ID: [0x01, 0x04, 0x05, 0x06, 0x07, 0x08, 0x82, 0x83].
// Detect that exact layout and restore physical Track 0 order [0x01, 0x82, 0x83, 0x04..0x08].
bool normalize_imdu_chess_img(std::vector<uint8_t> &raw) {
    if (raw.size() != 163840ULL) return false;
    static constexpr uint8_t kBootSig[7]   = {'C', 'h', 'e', 's', 's', ' ', '7'};
    static constexpr uint8_t kXorCx80[4]   = {0x81, 0xF1, 0x80, 0x00};
    static constexpr uint8_t kLoaderPro[6] = {0x0E, 0x1F, 0x88, 0x1E, 0x49, 0x00};
    if (std::memcmp(&raw[2], kBootSig, sizeof(kBootSig)) != 0) return false;
    if (std::memcmp(&raw[0x73], kXorCx80, sizeof(kXorCx80)) != 0) return false;
    if (std::memcmp(&raw[6 * 512], kLoaderPro, sizeof(kLoaderPro)) != 0) return false;
    if (std::memcmp(&raw[1 * 512], kLoaderPro, sizeof(kLoaderPro)) == 0) return false;

    std::vector<uint8_t> orig(raw.begin(), raw.begin() + 8 * 512);
    static constexpr size_t kOrder[8] = {0, 6, 7, 1, 2, 3, 4, 5};
    for (size_t dst = 0; dst < 8; ++dst) {
        std::copy_n(orig.begin() + static_cast<ptrdiff_t>(kOrder[dst] * 512),
                    512, raw.begin() + static_cast<ptrdiff_t>(dst * 512));
    }
    return true;
}

#ifdef USE_LIBPNG
bool write_png(const std::string &path, int w, int h, const std::vector<uint8_t> &rgb) {
    FILE *fp = std::fopen(path.c_str(), "wb");
    if (!fp) {
        std::cerr << "Error: cannot open PNG output: " << path << "\n";
        return false;
    }
    png_structp png_ptr = png_create_write_struct(PNG_LIBPNG_VER_STRING, nullptr, nullptr, nullptr);
    if (!png_ptr) {
        std::fclose(fp);
        return false;
    }
    png_infop info_ptr = png_create_info_struct(png_ptr);
    if (!info_ptr) {
        png_destroy_write_struct(&png_ptr, nullptr);
        std::fclose(fp);
        return false;
    }
    if (setjmp(png_jmpbuf(png_ptr))) {
        png_destroy_write_struct(&png_ptr, &info_ptr);
        std::fclose(fp);
        return false;
    }
    png_init_io(png_ptr, fp);
    png_set_IHDR(png_ptr, info_ptr, w, h, 8, PNG_COLOR_TYPE_RGB,
                 PNG_INTERLACE_NONE, PNG_COMPRESSION_TYPE_DEFAULT, PNG_FILTER_TYPE_DEFAULT);
    png_write_info(png_ptr, info_ptr);

    std::vector<png_bytep> rows(h);
    for (int y = 0; y < h; ++y) {
        rows[y] = const_cast<png_bytep>(&rgb[static_cast<size_t>(y) * w * 3]);
    }
    png_write_image(png_ptr, rows.data());
    png_write_end(png_ptr, nullptr);
    png_destroy_write_struct(&png_ptr, &info_ptr);
    std::fclose(fp);
    return true;
}
#else
// Zero-dependency RFC 2083 PNG writer (uncompressed zlib stored blocks)
// Used automatically when libpng is unavailable (e.g. minimal macOS/Windows setups).
uint32_t png_crc32(const uint8_t *data, size_t len) {
    uint32_t c = 0xFFFFFFFFu;
    for (size_t i = 0; i < len; ++i) {
        c ^= data[i];
        for (int k = 0; k < 8; ++k) {
            c = (c & 1u) ? (0xEDB88320u ^ (c >> 1)) : (c >> 1);
        }
    }
    return c ^ 0xFFFFFFFFu;
}

void append_be32(std::vector<uint8_t> &buf, uint32_t v) {
    buf.push_back(static_cast<uint8_t>((v >> 24) & 0xFF));
    buf.push_back(static_cast<uint8_t>((v >> 16) & 0xFF));
    buf.push_back(static_cast<uint8_t>((v >> 8) & 0xFF));
    buf.push_back(static_cast<uint8_t>(v & 0xFF));
}

void append_png_chunk(std::vector<uint8_t> &out, const char type[4], const std::vector<uint8_t> &payload) {
    append_be32(out, static_cast<uint32_t>(payload.size()));
    size_t type_pos = out.size();
    out.insert(out.end(), type, type + 4);
    out.insert(out.end(), payload.begin(), payload.end());
    uint32_t crc = png_crc32(out.data() + type_pos, 4 + payload.size());
    append_be32(out, crc);
}

bool write_png(const std::string &path, int w, int h, const std::vector<uint8_t> &rgb) {
    const size_t stride = static_cast<size_t>(w) * 3;
    std::vector<uint8_t> raw;
    raw.reserve(static_cast<size_t>(h) * (stride + 1));
    for (int y = 0; y < h; ++y) {
        raw.push_back(0x00); // Filter type 0 (None)
        const uint8_t *row = &rgb[static_cast<size_t>(y) * stride];
        raw.insert(raw.end(), row, row + stride);
    }

    // Wrap raw filtered scanlines in a valid zlib stream (DEFLATE stored blocks)
    std::vector<uint8_t> zstream;
    zstream.reserve(raw.size() + (raw.size() / 65535 + 1) * 5 + 6);
    zstream.push_back(0x78); // CMF: deflate, 32K window
    zstream.push_back(0x01); // FLG: no dict, check bits valid (0x7801 % 31 == 0)

    uint32_t s1 = 1, s2 = 0;
    for (uint8_t b : raw) {
        s1 = (s1 + b) % 65521u;
        s2 = (s2 + s1) % 65521u;
    }

    size_t pos = 0;
    while (pos < raw.size()) {
        size_t chunk = std::min<size_t>(65535u, raw.size() - pos);
        uint8_t bfinal = (pos + chunk == raw.size()) ? 0x01u : 0x00u;
        uint16_t len = static_cast<uint16_t>(chunk);
        uint16_t nlen = static_cast<uint16_t>(~len);
        zstream.push_back(bfinal);
        zstream.push_back(static_cast<uint8_t>(len & 0xFF));
        zstream.push_back(static_cast<uint8_t>((len >> 8) & 0xFF));
        zstream.push_back(static_cast<uint8_t>(nlen & 0xFF));
        zstream.push_back(static_cast<uint8_t>((nlen >> 8) & 0xFF));
        zstream.insert(zstream.end(), raw.begin() + static_cast<ptrdiff_t>(pos),
                       raw.begin() + static_cast<ptrdiff_t>(pos + chunk));
        pos += chunk;
    }
    append_be32(zstream, (s2 << 16) | s1);

    std::vector<uint8_t> png;
    static const uint8_t sig[8] = {0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A};
    png.insert(png.end(), sig, sig + 8);

    std::vector<uint8_t> ihdr;
    append_be32(ihdr, static_cast<uint32_t>(w));
    append_be32(ihdr, static_cast<uint32_t>(h));
    ihdr.push_back(8); // bit depth
    ihdr.push_back(2); // color type: Truecolor RGB
    ihdr.push_back(0); // compression method
    ihdr.push_back(0); // filter method
    ihdr.push_back(0); // interlace: none
    append_png_chunk(png, "IHDR", ihdr);
    append_png_chunk(png, "IDAT", zstream);
    append_png_chunk(png, "IEND", {});

    std::ofstream f(path, std::ios::binary);
    if (!f || !f.write(reinterpret_cast<const char *>(png.data()), static_cast<std::streamsize>(png.size()))) {
        std::cerr << "Error: cannot write PNG output: " << path << "\n";
        return false;
    }
    return true;
}
#endif

bool write_wav(const std::string &path, int sample_rate, const std::vector<int16_t> &stereo_samples) {
    std::ofstream f(path, std::ios::binary);
    if (!f) {
        std::cerr << "Error: cannot open WAV output: " << path << "\n";
        return false;
    }
    const uint32_t data_bytes = static_cast<uint32_t>(stereo_samples.size() * sizeof(int16_t));
    const uint32_t riff_size  = 36U + data_bytes;
    const uint32_t sr         = static_cast<uint32_t>(sample_rate > 0 ? sample_rate : 48000);
    const uint32_t byte_rate  = sr * 4U; // 2 ch * 16-bit
    auto put_u16 = [&](uint16_t v) {
        uint8_t b[2] = {static_cast<uint8_t>(v & 0xFF), static_cast<uint8_t>((v >> 8) & 0xFF)};
        f.write(reinterpret_cast<const char *>(b), 2);
    };
    auto put_u32 = [&](uint32_t v) {
        uint8_t b[4] = {
            static_cast<uint8_t>(v & 0xFF), static_cast<uint8_t>((v >> 8) & 0xFF),
            static_cast<uint8_t>((v >> 16) & 0xFF), static_cast<uint8_t>((v >> 24) & 0xFF)
        };
        f.write(reinterpret_cast<const char *>(b), 4);
    };
    f.write("RIFF", 4);
    put_u32(riff_size);
    f.write("WAVE", 4);
    f.write("fmt ", 4);
    put_u32(16U);      // PCM fmt chunk size
    put_u16(1U);       // AudioFormat = 1 (PCM)
    put_u16(2U);       // NumChannels = 2 (stereo)
    put_u32(sr);       // SampleRate
    put_u32(byte_rate);// ByteRate
    put_u16(4U);       // BlockAlign
    put_u16(16U);      // BitsPerSample
    f.write("data", 4);
    put_u32(data_bytes);
    if (data_bytes > 0) {
        f.write(reinterpret_cast<const char *>(stereo_samples.data()), static_cast<std::streamsize>(data_bytes));
    }
    if (!f) {
        std::cerr << "Error: failed writing WAV output: " << path << "\n";
        return false;
    }
    return true;
}

} // namespace

int main(int argc, char **argv) {
    std::string bios_path;
    std::string rom_lo_path;
    std::string rom_hi_path;
    std::string sys_rom_path;
    std::string snd_rom_path;
    std::string kbd_rom_path;
    std::string floppy_path[2];
    bool floppy_readonly[2] = {false, false};
    std::string hd_path;
    bool hd_readonly = false;
    std::string cf_path;
    bool cf_readonly = false;
    std::string cart_path[2];
    std::string cart_lo_path[2];
    std::string cart_hi_path[2];
    bool cart_nvram_en[2] = {false, false};
    std::string cart_nvram_path[2];
    std::string nvram_path;
    bool sys_nvram_en = true;
    bool boot_to_setup = false;
    uint8_t ram_cfg = 0;  // 0=Auto by BIOS, 1=256 KB, 2=512 KB
    uint8_t vram_cfg = 0; // 0=Auto by BIOS, 1=32 KB, 2=128 KB
    bool mouse_port_a = false;
    int beeper_hz = 2400;
    std::string screenshot_path;
    std::string record_path;
    std::string wav_path;
    std::string trace_path;
    uint64_t max_cycles = 100000;
    bool cycles_explicit = false;
    int max_frames = 0;
    bool stop_on_hlt = false;
    bool log_io = false;
    bool log_fdc = false;
    bool log_pcb = false;
    bool log_vdp = false;
    bool log_gcp = false;
    bool log_snd = false;
    bool log_rs232 = false;
    bool log_sasi = false;
    bool log_cf = false;
    bool stereo_en = false;
    bool rs232_en = false;
    bool sasi_en = false;
    bool cf_en = false;
    bool no_rs232_explicit = false;
    bool no_sasi_explicit = false;
    mindset_rs232::Rs232Bridge::Mode rs232_mode = mindset_rs232::Rs232Bridge::Mode::IDLE;
    int rs232_tcp_port = 0;
    int rs232_baud = 9600;
    bool composite_mode = false;
    float ntsc_hue = 0.0f;
    bool gui_mode = false;
    int gui_scale = 1;
    bool enable_audio = true;
    int audio_rate = 48000;
    bool grab_mouse = false;
    bool enable_imgui = true;

    for (int i = 1; i < argc; ++i) {
        std::string raw_arg = argv[i];
        if (!raw_arg.empty() && raw_arg[0] == '+') continue; // Verilator plusarg
        std::string arg = raw_arg;
        std::string eq_val;
        bool has_eq = false;
        size_t eq_pos = raw_arg.find('=');
        if (eq_pos != std::string::npos && raw_arg.rfind("--", 0) == 0) {
            arg = raw_arg.substr(0, eq_pos);
            eq_val = raw_arg.substr(eq_pos + 1);
            has_eq = true;
        }
        auto take_val = [&](std::string &out) -> bool {
            if (has_eq) {
                out = eq_val;
                return true;
            }
            if (i + 1 < argc) {
                out = argv[++i];
                return true;
            }
            std::cerr << "Error: missing value for option: " << arg << "\n";
            return false;
        };
        std::string val;
        if (arg == "--bios") {
            if (!take_val(bios_path)) return 1;
        } else if (arg == "--rom-lo") {
            if (!take_val(rom_lo_path)) return 1;
        } else if (arg == "--rom-hi") {
            if (!take_val(rom_hi_path)) return 1;
        } else if (arg == "--sys-rom") {
            if (!take_val(sys_rom_path)) return 1;
        } else if (arg == "--snd-rom") {
            if (!take_val(snd_rom_path)) return 1;
        } else if (arg == "--kbd-rom") {
            if (!take_val(kbd_rom_path)) return 1;
        } else if (arg == "--nvram") {
            if (!take_val(nvram_path)) return 1;
        } else if (arg == "--setup" || arg == "--sys-config") {
            boot_to_setup = true;
        } else if (arg == "--power-fail") {
            sys_nvram_en = false;
        } else if (arg == "--mindset2") {
            ram_cfg = 2;
            vram_cfg = 2;
        } else if (arg == "--m1001") {
            ram_cfg = 1;
            vram_cfg = 1;
        } else if (arg == "--ram-kb") {
            if (!take_val(val)) return 1;
            int kb = std::atoi(val.c_str());
            if (kb == 256) {
                ram_cfg = 1;
            } else if (kb == 512) {
                ram_cfg = 2;
            } else {
                std::cerr << "Error: invalid --ram-kb value '" << val << "' (must be 256 or 512)\n";
                return 1;
            }
        } else if (arg == "--vram-kb") {
            if (!take_val(val)) return 1;
            int kb = std::atoi(val.c_str());
            if (kb == 32) {
                vram_cfg = 1;
            } else if (kb == 128) {
                vram_cfg = 2;
            } else {
                std::cerr << "Error: invalid --vram-kb value '" << val << "' (must be 32 or 128)\n";
                return 1;
            }
        } else if (arg == "--floppy-a") {
            if (!take_val(floppy_path[0])) return 1;
        } else if (arg == "--floppy-a-ro") {
            floppy_readonly[0] = true;
        } else if (arg == "--floppy-b") {
            if (!take_val(floppy_path[1])) return 1;
        } else if (arg == "--floppy-b-ro") {
            floppy_readonly[1] = true;
        } else if (arg == "--hd" || arg == "--hdd") {
            if (!take_val(hd_path)) return 1;
            if (!no_sasi_explicit) sasi_en = true;
        } else if (arg == "--hd-ro") {
            hd_readonly = true;
        } else if (arg == "--cf") {
            if (!take_val(cf_path)) return 1;
            cf_en = true;
        } else if (arg == "--cf-ro") {
            cf_readonly = true;
        } else if (arg == "--sasi") {
            sasi_en = true;
            no_sasi_explicit = false;
        } else if (arg == "--no-sasi") {
            sasi_en = false;
            no_sasi_explicit = true;
        } else if (arg == "--cart1") {
            if (!take_val(cart_path[0])) return 1;
        } else if (arg == "--cart1-lo") {
            if (!take_val(cart_lo_path[0])) return 1;
        } else if (arg == "--cart1-hi") {
            if (!take_val(cart_hi_path[0])) return 1;
        } else if (arg == "--cart1-nvram") {
            cart_nvram_en[0] = true;
        } else if (arg == "--cart1-nvram-file") {
            if (!take_val(cart_nvram_path[0])) return 1;
            cart_nvram_en[0] = true;
        } else if (arg == "--cart2") {
            if (!take_val(cart_path[1])) return 1;
        } else if (arg == "--cart2-lo") {
            if (!take_val(cart_lo_path[1])) return 1;
        } else if (arg == "--cart2-hi") {
            if (!take_val(cart_hi_path[1])) return 1;
        } else if (arg == "--cart2-nvram") {
            cart_nvram_en[1] = true;
        } else if (arg == "--cart2-nvram-file") {
            if (!take_val(cart_nvram_path[1])) return 1;
            cart_nvram_en[1] = true;
        } else if (arg == "--stereo") {
            stereo_en = true;
        } else if (arg == "--no-stereo") {
            stereo_en = false;
        } else if (arg == "--mouse-port") {
            if (!take_val(val)) return 1;
            if (val == "a" || val == "A") {
                mouse_port_a = true;
            } else if (val == "b" || val == "B") {
                mouse_port_a = false;
            } else {
                std::cerr << "Error: invalid --mouse-port value (use 'a' or 'b'): " << val << "\n";
                return 1;
            }
        } else if (arg == "--beeper-hz") {
            if (!take_val(val)) return 1;
            beeper_hz = std::max(0, std::min(20000, std::atoi(val.c_str())));
        } else if (arg == "--rs232") {
            rs232_en = true;
            no_rs232_explicit = false;
        } else if (arg == "--no-rs232") {
            rs232_en = false;
            no_rs232_explicit = true;
        } else if (arg == "--rs232-loopback") {
            if (!no_rs232_explicit) rs232_en = true;
            rs232_mode = mindset_rs232::Rs232Bridge::Mode::LOOPBACK;
        } else if (arg == "--rs232-tcp") {
            if (!take_val(val)) return 1;
            rs232_tcp_port = std::atoi(val.c_str());
            if (rs232_tcp_port <= 0 || rs232_tcp_port > 65535) {
                std::cerr << "Error: invalid TCP port for --rs232-tcp: " << val << "\n";
                return 1;
            }
            if (!no_rs232_explicit) rs232_en = true;
            rs232_mode = mindset_rs232::Rs232Bridge::Mode::TCP;
        } else if (arg == "--rs232-baud") {
            if (!take_val(val)) return 1;
            rs232_baud = std::atoi(val.c_str());
        } else if (arg == "--composite" || arg == "--ntsc") {
            composite_mode = true;
        } else if (arg == "--ntsc-hue") {
            if (!take_val(val)) return 1;
            ntsc_hue = static_cast<float>(std::atof(val.c_str()));
        } else if (arg == "--gui" || arg == "--sdl") {
            gui_mode = true;
        } else if (arg == "--scale") {
            if (!take_val(val)) return 1;
            gui_scale = std::atoi(val.c_str());
        } else if (arg == "--no-audio") {
            enable_audio = false;
        } else if (arg == "--audio-rate") {
            if (!take_val(val)) return 1;
            audio_rate = std::atoi(val.c_str());
        } else if (arg == "--mouse-grab") {
            grab_mouse = true;
        } else if (arg == "--no-imgui") {
            enable_imgui = false;
        } else if (arg == "--cycles") {
            if (!take_val(val)) return 1;
            max_cycles = std::strtoull(val.c_str(), nullptr, 0);
            cycles_explicit = true;
        } else if (arg == "--frames") {
            if (!take_val(val)) return 1;
            max_frames = std::atoi(val.c_str());
        } else if (arg == "--screenshot") {
            if (!take_val(screenshot_path)) return 1;
        } else if (arg == "--record" || arg == "--video") {
            if (!take_val(record_path)) return 1;
        } else if (arg == "--wav") {
            if (!take_val(wav_path)) return 1;
        } else if (arg == "--trace") {
            if (!take_val(trace_path)) return 1;
        } else if (arg == "--stop-on-hlt") {
            stop_on_hlt = true;
        } else if (arg == "--log-io") {
            log_io = true;
        } else if (arg == "--log-fdc") {
            log_fdc = true;
        } else if (arg == "--log-pcb") {
            log_pcb = true;
        } else if (arg == "--log-vdp") {
            log_vdp = true;
        } else if (arg == "--log-gcp") {
            log_gcp = true;
        } else if (arg == "--log-snd") {
            log_snd = true;
        } else if (arg == "--log-rs232") {
            log_rs232 = true;
        } else if (arg == "--log-sasi") {
            log_sasi = true;
        } else if (arg == "--log-cf") {
            log_cf = true;
        } else if (arg == "--help" || arg == "-h") {
            std::cout << "Usage: Vmindset_top [--bios <32k|38k|64k|70k.bin> | --rom-lo <lo> --rom-hi <hi>]\n"
                      << "                    [--sys-rom <2k.bin>] [--snd-rom <2k.bin>] [--kbd-rom <2k.bin>]\n"
                      << "                    [--mindset2 | --m1001] [--ram-kb <256|512>] [--vram-kb <32|128>]\n"
                      << "                    [--nvram <sys.nvram>] [--setup | --sys-config] [--power-fail]\n"
                      << "                    [--floppy-a <img.dsk> [--floppy-a-ro]] [--floppy-b <img.dsk> [--floppy-b-ro]]\n"
                      << "                    [--hd <disk.hdv> [--hd-ro]] [--sasi | --no-sasi] [--cf <card.img> [--cf-ro]]\n"
                      << "                    [--cart1 <rom.bin> | --cart1-lo <lo[,lo2]> --cart1-hi <hi[,hi2]>] [--cart1-nvram | --cart1-nvram-file <f>]\n"
                      << "                    [--cart2 <rom.bin> | --cart2-lo <lo[,lo2]> --cart2-hi <hi[,hi2]>] [--cart2-nvram | --cart2-nvram-file <f>]\n"
                      << "                    [--rs232 | --rs232-loopback | --rs232-tcp <port> [--rs232-baud <Hz>] | --no-rs232]\n"
                      << "                    [--stereo | --no-stereo] [--beeper-hz <Hz>] [--mouse-port <a|b>]\n"
                      << "                    [--composite [--ntsc-hue <deg>]]\n"
                      << "                    [--gui [--scale <N>] [--no-audio] [--audio-rate <Hz>] [--mouse-grab] [--no-imgui]]\n"
                      << "                    [--cycles <N>] [--frames <N>] [--stop-on-hlt]\n"
                      << "                    [--screenshot <out.png>] [--record <out.avi|mp4>] [--wav <out.wav>] [--trace <out.vcd>]\n"
                      << "                    [--log-io] [--log-fdc] [--log-pcb] [--log-vdp] [--log-gcp] [--log-snd] [--log-rs232] [--log-sasi] [--log-cf]\n"
#ifdef USE_SDL2
                      << "\nSDL2 GUI Controls (built with SDL2"
#ifdef USE_IMGUI
                      << " + Dear ImGui"
#endif
                      << " support):\n"
                      << "  Click window    Capture mouse for Mindset mouse input\n"
                      << "  Right Ctrl      Release captured mouse (or Ctrl+Shift+G)\n"
                      << "  Ctrl+Shift+O    Toggle Dear ImGui menu bar & windows\n"
                      << "  Ctrl+Shift+P    Pause / resume simulation\n"
                      << "  Ctrl+Shift+B    Open Mindset System Configuration (also F11, Alt+F11, Ctrl+Shift+F11, or --setup)\n"
                      << "  Ctrl+Shift+A    Send Mindset Alt-Reset (Alt+F12) to exit System Config & boot Disk\n"
                      << "  Ctrl+Shift+C    Toggle NTSC composite artifact/gamma filter (NTSC / RGB)\n"
                      << "  Ctrl+Shift+F    Toggle fullscreen\n"
                      << "  Ctrl+Shift+M    Toggle audio mute\n"
                      << "  Ctrl+Shift+R    Hard reset Mindset\n"
                      << "  Ctrl+Shift+S    Save PNG screenshot (mindset_snap_NNNN.png)\n"
                      << "  Ctrl+Shift+V    Start / stop video+audio recording (mindset_rec_NNNN.avi)\n"
                      << "  Ctrl+Shift+X    Swap Floppy A <-> Floppy B at runtime\n"
                      << "  Ctrl+Shift+Q    Quit simulator\n"
#else
                      << "\nNote: Built without SDL2 (USE_SDL2=0). Rebuild with SDL2 installed for --gui.\n"
#endif
                      ;
            return 0;
        } else {
            std::cerr << "Error: unknown option: " << raw_arg << " (use --help for usage)\n";
            return 1;
        }
    }

    std::vector<const char *> vargs(argv, argv + argc);
    if (log_gcp) {
        vargs.push_back("+log-gcp");
    }
    Verilated::commandArgs(static_cast<int>(vargs.size()), vargs.data());

#ifndef USE_SDL2
    if (gui_mode) {
        std::cerr << "Error: --gui requested, but Vmindset_top was built without SDL2.\n"
                  << "Install SDL2 (libsdl2-dev / brew install sdl2 / mingw-w64-ucrt-x86_64-SDL2)\n"
                  << "and rebuild with `make -C sim clean && make -C sim sim`.\n";
        return 1;
    }
#endif

    // Build BIOS, MCU ROM, cartridge, floppy, and hard disk images
    std::vector<uint8_t> bios_data, sys_rom_data, snd_rom_data, kbd_rom_data;
    std::vector<uint8_t> cart_data[2];
    std::vector<uint8_t> cart_nvram_data[2];
    std::vector<uint8_t> floppy_data[2];
    bool floppy_dirty[2] = {false, false};
    bool floppy_was_imd[2] = {false, false};
    std::vector<uint8_t> hd_data;
    bool hd_dirty = false;
    std::vector<uint8_t> cf_data;
    bool cf_dirty = false;
    if (!bios_path.empty()) {
        if (!read_file(bios_path, bios_data)) return 1;
    } else if (!rom_lo_path.empty() && !rom_hi_path.empty()) {
        std::vector<uint8_t> lo, hi;
        if (!read_file(rom_lo_path, lo) || !read_file(rom_hi_path, hi)) return 1;
        size_t n = std::min(lo.size(), hi.size());
        bios_data.resize(n * 2);
        for (size_t i = 0; i < n; ++i) {
            bios_data[2 * i]     = lo[i];
            bios_data[2 * i + 1] = hi[i];
        }
    }
    if (!sys_rom_path.empty() && !read_file(sys_rom_path, sys_rom_data)) return 1;
    if (!snd_rom_path.empty() && !read_file(snd_rom_path, snd_rom_data)) return 1;
    if (!kbd_rom_path.empty() && !read_file(kbd_rom_path, kbd_rom_data)) return 1;

    const bool bios_is_64k = (bios_data.size() > 0x9800ULL);
    const int eff_ram_kb = (ram_cfg == 0) ? (bios_is_64k ? 512 : 256) : ((ram_cfg == 2) ? 512 : 256);
    const int eff_vram_kb = (vram_cfg == 0) ? (bios_is_64k ? 128 : 32) : ((vram_cfg == 2) ? 128 : 32);
    if (!bios_data.empty()) {
        const size_t rst_ofs = (bios_data.size() >= 0x10000ULL) ? 0xFFF0ULL
                             : ((bios_data.size() >= 0x8000ULL) ? 0x7FF0ULL : 0ULL);
        if (!rom_lo_path.empty() && !rom_hi_path.empty() && rst_ofs > 0 && bios_data.size() >= rst_ofs + 2) {
            const uint8_t b0 = bios_data[rst_ofs];
            const uint8_t b1 = bios_data[rst_ofs + 1];
            if (b0 != 0xEA && b0 != 0xBA && (b1 == 0xEA || b1 == 0xBA)) {
                std::fprintf(stderr,
                             "Warning: BIOS reset vector at 0x%zX starts with 0x%02X 0x%02X -- "
                             "--rom-lo and --rom-hi appear swapped!\n",
                             rst_ofs, b0, b1);
            }
        }
        if (bios_is_64k && bios_data.size() < 0x11800ULL && sys_rom_data.empty()) {
            std::fprintf(stderr,
                         "Warning: flat 64 KB BIOS loaded without --sys-rom/--snd-rom/--kbd-rom "
                         "(or 70 KB boot.rom); auxiliary MCUs will have blank ROMs.\n");
        }
        std::printf("BIOS: %s | %d KB RAM, %d KB VRAM\n",
                    bios_is_64k ? "64 KB (Mindset II, 0xF0000-0xFFFFF)"
                                : "32 KB (M1001, 0xF8000-0xFFFFF)",
                    eff_ram_kb, eff_vram_kb);
    }
    for (int c = 0; c < 2; ++c) {
        const size_t pure_nv_max = (c == 0) ? 65536ULL : 32768ULL;
        if (!cart_path[c].empty()) {
            if (!read_file(cart_path[c], cart_data[c])) return 1;
        } else if (!cart_lo_path[c].empty() && !cart_hi_path[c].empty()) {
            std::vector<uint8_t> lo, hi;
            if (!read_concat_files(cart_lo_path[c], lo) || !read_concat_files(cart_hi_path[c], hi)) return 1;
            size_t n = std::min(lo.size(), hi.size());
            cart_data[c].resize(n * 2);
            for (size_t i = 0; i < n; ++i) {
                cart_data[c][2 * i]     = lo[i];
                cart_data[c][2 * i + 1] = hi[i];
            }
        }
        if (!cart_data[c].empty()) {
            const size_t orig_sz = cart_data[c].size();
            if (orig_sz > 131072ULL) {
                std::cerr << "Error: Cart " << (c + 1) << " ROM is " << orig_sz
                          << " bytes; maximum slot size is 131072 bytes (128 KB).\n";
                return 1;
            }
            bool valid_hdr = (orig_sz >= 8 && cart_data[c][0] == 0x41 && cart_data[c][1] == 0x44);
            bool swapped_hdr = (orig_sz >= 8 && cart_data[c][0] == 0x44 && cart_data[c][1] == 0x41);
            bool concat_hdr = (!valid_hdr && orig_sz >= 8192 && (orig_sz & 1U) == 0 &&
                               cart_data[c][0] == 0x41 && cart_data[c][orig_sz / 2] == 0x44);
            uint16_t flags = (orig_sz >= 4)
                ? static_cast<uint16_t>(cart_data[c][2] | (cart_data[c][3] << 8))
                : 0;
            size_t pad_sz = (orig_sz > 65536ULL) ? 131072ULL
                          : ((c == 1 && orig_sz <= 32768ULL) ? 32768ULL : 65536ULL);
            if (cart_data[c].size() < pad_sz) {
                cart_data[c].resize(pad_sz, 0xFF);
            }
            const bool has_upper_rom = (pad_sz > 65536ULL);
            std::printf("Loaded Cart %d (%s): %zu bytes%s%s\n",
                        c + 1, (c == 0) ? "0x80000" : "0xC0000", orig_sz,
                        (cart_nvram_en[c] && !has_upper_rom) ? " + 4 KB NVRAM" : "",
                        valid_hdr ? ((flags & 0x0010U) ? " (Mindset ROM \"AD\", bootable)" : " (Mindset ROM \"AD\")") : "");
            if (cart_nvram_en[c] && has_upper_rom) {
                std::fprintf(stderr,
                             "Note: Cart %d ROM exceeds 64 KB (%zu bytes); upper 64 KB ROM overrides 4 KB hybrid NVRAM.\n",
                             c + 1, orig_sz);
            }
            if (swapped_hdr) {
                std::fprintf(stderr,
                             "Warning: Cart %d starts with \"DA\" (0x44 0x41) instead of Mindset magic \"AD\" (0x41 0x44) -- "
                             "--cart%d-lo and --cart%d-hi appear swapped!\n",
                             c + 1, c + 1, c + 1);
            } else if (concat_hdr) {
                std::fprintf(stderr,
                             "Warning: Cart %d looks like concatenated LO+HI EPROM halves instead of byte-interleaved ROM -- "
                             "pass --cart%d-lo <LO> --cart%d-hi <HI> so the BIOS recognizes \"AD\"!\n",
                             c + 1, c + 1, c + 1);
            }
        } else if (cart_nvram_en[c]) {
            std::printf("Enabled Cart %d (%s): %zu KB NVRAM\n",
                        c + 1, (c == 0) ? "0x80000" : "0xC0000", pure_nv_max / static_cast<size_t>(1024));
        }
        if (!cart_nvram_path[c].empty()) {
            const size_t nv_max = cart_data[c].empty() ? pure_nv_max : static_cast<size_t>(4096);
            std::ifstream cnv(cart_nvram_path[c], std::ios::binary | std::ios::ate);
            if (cnv) {
                std::streamsize sz = cnv.tellg();
                cnv.seekg(0, std::ios::beg);
                size_t to_read = std::min(static_cast<size_t>(std::max<std::streamsize>(0, sz)), nv_max);
                if (to_read > 0) {
                    cart_nvram_data[c].resize(to_read);
                    if (cnv.read(reinterpret_cast<char *>(cart_nvram_data[c].data()),
                                 static_cast<std::streamsize>(to_read))) {
                        std::printf("Loaded Cart %d %s NVRAM: %s (%zu bytes)\n",
                                    c + 1, cart_data[c].empty() ? "pure" : "hybrid",
                                    cart_nvram_path[c].c_str(), to_read);
                    } else {
                        cart_nvram_data[c].clear();
                    }
                }
            } else {
                std::printf("Cart %d %s NVRAM: %s not found; starting blank (will save %zu bytes on exit)\n",
                            c + 1, cart_data[c].empty() ? "pure" : "hybrid",
                            cart_nvram_path[c].c_str(), nv_max);
            }
        }
    }
    for (int d = 0; d < 2; ++d) {
        if (!floppy_path[d].empty()) {
            std::vector<uint8_t> raw_in;
            if (!read_file(floppy_path[d], raw_in)) return 1;
            bool was_imd = decode_imd_to_raw(raw_in, floppy_data[d]);
            floppy_was_imd[d] = was_imd;
            bool was_imdu_chess = false;
            if (!was_imd) {
                floppy_data[d] = std::move(raw_in);
                was_imdu_chess = normalize_imdu_chess_img(floppy_data[d]);
            }
            std::printf("Mounted Floppy %c: %s (%zu bytes%s%s, %s%s)\n",
                        'A' + d, floppy_path[d].c_str(), floppy_data[d].size(),
                        was_imd ? " decoded from IMD" : "",
                        was_imdu_chess ? " normalized IMDU-sorted Chess 7.0 Track 0" : "",
                        describe_floppy_geom(floppy_data[d].size()),
                        floppy_readonly[d] ? ", read-only" : "");
        }
    }
    if (!hd_path.empty()) {
        if (!read_file(hd_path, hd_data)) return 1;
        const char *hd_geom = (hd_data.size() <= 12582912ULL)
            ? "Type 0: 306x4x17 ~10MB ST-412"
            : ((hd_data.size() <= 31457280ULL)
                ? "Type 2: 612x4x17 ~20MB HH-725"
                : "Type 3: 841x8x17 ~57MB");
        std::printf("Mounted SASI Hard Disk C: %s (%zu bytes, %s%s)\n",
                    hd_path.c_str(), hd_data.size(), hd_geom,
                    hd_readonly ? ", read-only" : "");
    }
    if (!cf_path.empty()) {
        if (!read_file(cf_path, cf_data)) return 1;
        std::printf("Inserted CompactFlash card: %s (%zu sectors%s)\n",
                    cf_path.c_str(), cf_data.size() / 512U, cf_readonly ? ", read-only" : "");
        if (cart_data[0].empty() && cart_data[1].empty())
            std::printf("Note: the card needs the XTIDE Universal BIOS cartridge (--cart1 or --cart2).\n");
    }

    std::vector<uint8_t> nvram_data;
    if (!nvram_path.empty()) {
        std::ifstream nvf(nvram_path, std::ios::binary | std::ios::ate);
        if (nvf) {
            std::streamsize sz = nvf.tellg();
            nvf.seekg(0, std::ios::beg);
            if (sz >= 32) {
                nvram_data.resize(32);
                if (nvf.read(reinterpret_cast<char *>(nvram_data.data()), 32)) {
                    std::printf("Loaded System NVRAM: %s (32 bytes, cfg=0x%02X, pos=0x%02X)\n",
                                nvram_path.c_str(), nvram_data[0x1D], nvram_data[0x1E]);
                } else {
                    nvram_data.clear();
                }
            } else {
                std::cerr << "Warning: NVRAM file " << nvram_path
                          << " is smaller than 32 bytes; using battery defaults.\n";
            }
        } else {
            std::printf("System NVRAM: %s not found; using battery defaults (will save on exit)\n",
                        nvram_path.c_str());
        }
    }

    mindset_rs232::Rs232Bridge rs232_bridge;
    if (!rs232_bridge.init(rs232_mode, rs232_tcp_port, rs232_baud, log_rs232)) {
        return 1;
    }

#ifdef USE_SDL2
    mindset_sdl::SdlFrontend sdl;
    if (gui_mode) {
        if (!sdl.init(FRAME_W, FRAME_H, gui_scale, enable_audio, audio_rate, grab_mouse, enable_imgui)) {
            return 1;
        }
        if (!sys_nvram_en) {
            std::printf("SDL2 GUI ready (--power-fail). Press Alt+F12 or Ctrl+Shift+A to exit System Configuration and boot.\n");
        } else if (boot_to_setup) {
            std::printf("SDL2 GUI ready (--setup). Entering Mindset System Configuration (press Alt+F12 or Ctrl+Shift+A to exit and boot).\n");
        } else {
            std::printf("SDL2 GUI ready. Battery-backed NVRAM/RTC active (auto-boot; open System Config via F11, Alt+F11, or Ctrl+Shift+B).\n");
        }
    }
#endif

    Vmindset_top top;
#ifdef USE_TRACE
    VerilatedVcdC *tfp = nullptr;
    if (!trace_path.empty()) {
        Verilated::traceEverOn(true);
        tfp = new VerilatedVcdC;
        top.trace(tfp, 99);
        tfp->open(trace_path.c_str());
    }
#else
    if (!trace_path.empty()) {
        std::cerr << "Warning: --trace ignored because simulator was built with TRACE=0.\n";
    }
#endif

    g_sim_time = 0;
    auto tick = [&]() {
        top.clk_sys = 0;
        top.eval();
#ifdef USE_TRACE
        if (tfp) tfp->dump(g_sim_time);
#endif
        g_sim_time++;
        top.clk_sys = 1;
        top.eval();
#ifdef USE_TRACE
        if (tfp) tfp->dump(g_sim_time);
#endif
        g_sim_time++;
    };

    // Assert reset
    top.reset = 1;
    top.ioctl_download = 0;
    top.ioctl_index = 0;
    top.ioctl_addr = 0;
    top.ioctl_dout = 0;
    top.ioctl_wr = 0;
    top.ps2_key = 0;
    top.ps2_mouse = 0;
    top.joystick_0 = 0;
    top.mouse_port_a = mouse_port_a ? 1 : 0;
    top.stereo_en = stereo_en ? 1 : 0;
    top.beeper_hz = static_cast<uint16_t>(beeper_hz);
    top.rs232_en = rs232_en ? 1 : 0;
    top.sasi_en = sasi_en ? 1 : 0;
    top.cf_en = cf_en ? 1 : 0;
    top.cart_nvram_en = (cart_nvram_en[0] ? 1 : 0) | (cart_nvram_en[1] ? 2 : 0);
    top.sys_nvram_en = sys_nvram_en ? 1 : 0;
    top.ram_cfg = ram_cfg;
    top.vram_cfg = vram_cfg;
    top.sys_nvram_raddr = 0;
    top.cart_nv_rd_en = 0;
    top.cart_nv_rd_sel = 0;
    top.cart_nv_rd_addr = 0;
    top.bk_nv_wr = 0;
    top.bk_nv_sel = 0;
    top.bk_nv_addr = 0;
    top.bk_nv_wdata = 0;
    top.ext_ram_rdata = 0;
    top.ext_ram_ack = 0;
    if (sys_nvram_en) {
        uint32_t rw0 = 0, rw1 = 0, rw2 = 0;
        fill_host_rtc(rw0, rw1, rw2, false);
        top.rtc[0] = rw0;
        top.rtc[1] = rw1;
        top.rtc[2] = rw2;
    } else {
        top.rtc[0] = 0;
        top.rtc[1] = 0;
        top.rtc[2] = 0;
    }
    top.uart_rxd = 1;
    top.uart_cts = 0;
    top.uart_dsr = 0;
    top.img_mounted = 0;
    top.cf_img_mounted = 0;
    top.cf_sd_ack = 0;
    top.img_readonly = 0;
    top.img_size = 0;
    top.sd_ack = 0;
    top.sd_buff_addr = 0;
    top.sd_buff_dout = 0;
    top.sd_buff_wr = 0;
    top.ext_int = 0;
    top.ext_drq = 0;
    top.tmrin = 0;
    for (int i = 0; i < 8; ++i) tick();

    auto load_rom_at = [&](uint8_t idx, uint32_t base_addr, const std::vector<uint8_t> &data) {
        if (data.empty()) return;
        top.ioctl_download = 1;
        top.ioctl_index = idx;
        for (size_t addr = 0; addr < data.size(); ++addr) {
            top.ioctl_addr = base_addr + static_cast<uint32_t>(addr);
            top.ioctl_dout = data[addr];
            top.ioctl_wr = 1;
            tick();
        }
        top.ioctl_wr = 0;
        top.ioctl_download = 0;
        tick();
    };
    auto load_rom = [&](uint8_t idx, const std::vector<uint8_t> &data) {
        load_rom_at(idx, 0U, data);
    };

    auto mount_floppies = [&]() {
        for (int d = 0; d < 2; ++d) {
            top.img_size = static_cast<uint64_t>(floppy_data[d].size());
            top.img_readonly = floppy_readonly[d] ? 1 : 0;
            top.img_mounted = (1U << d);
            tick();
            top.img_mounted = 0;
            tick();
        }
        if (!hd_data.empty()) {
            top.img_size = static_cast<uint64_t>(hd_data.size());
            top.img_readonly = hd_readonly ? 1 : 0;
            top.img_mounted = (1U << 2);
            tick();
            top.img_mounted = 0;
            tick();
        }
    };

    // Load ROMs and optional System/Cartridge NVRAM via ioctl_download while in reset
    load_rom(0, bios_data);
    load_rom(1, sys_rom_data);
    load_rom(2, snd_rom_data);
    load_rom(3, kbd_rom_data);
    load_rom(4, cart_data[0]);
    load_rom(5, cart_data[1]);
    load_rom(6, nvram_data);
    for (int c = 0; c < 2; ++c) {
        if (!cart_nvram_data[c].empty()) {
            if (cart_data[c].empty()) {
                // Pure NVRAM (64 KB Cart 1 / 32 KB Cart 2) via indices 7 / 8
                load_rom_at(static_cast<uint8_t>(7 + c), 0U, cart_nvram_data[c]);
            } else if (cart_data[c].size() <= 65536ULL) {
                // Hybrid 4 KB NVRAM via indices 9 / 10
                load_rom(static_cast<uint8_t>(9 + c), cart_nvram_data[c]);
            }
        }
    }

    // Release reset and mount any floppy images
    top.reset = 0;
    tick();
    mount_floppies();
    if (!cf_data.empty()) {
        // Only once: a card that is put in again starts in 16-bit mode
        top.img_size = static_cast<uint64_t>(cf_data.size());
        top.img_readonly = cf_readonly ? 1 : 0;
        top.cf_img_mounted = 1;
        tick();
        top.cf_img_mounted = 0;
        tick();
    }

    // Virtual SD sector state machine for floppy A & B
    int sd_active_drv = -1;
    bool sd_active_wr = false;
    uint32_t sd_active_lba = 0;
    int sd_byte_pos = 0;
    int sd_wr_phase = 0;

    std::vector<uint8_t> fb(FRAME_W * FRAME_H * 3, 0);
    std::vector<uint8_t> completed_fb(FRAME_W * FRAME_H * 3, 0);
    std::vector<uint8_t> composite_fb(FRAME_W * FRAME_H * 3, 0);
    mindset_ntsc::CompositeFilter ntsc_filter(ntsc_hue);
    bool have_frame = false;

    auto prepare_display_fb = [&](const std::vector<uint8_t> &raw) -> const std::vector<uint8_t> & {
        if (!composite_mode) return raw;
        ntsc_filter.apply(FRAME_W, FRAME_H, raw, composite_fb, static_cast<int>(top.dbg_vdp_dx));
        return composite_fb;
    };

    // Optional headless/GUI stereo WAV recorder (exact 28.636363 MHz -> audio_rate Hz decimation)
    const bool record_wav = !wav_path.empty();
    const int wav_rate = (audio_rate > 0) ? audio_rate : 48000;
    constexpr uint64_t CLK_SYS_NUM = 315000000ULL;
    constexpr uint64_t CLK_SYS_DEN = 11ULL;
    uint64_t wav_phase = 0;
    int64_t wav_sum_l = 0;
    int64_t wav_sum_r = 0;
    int64_t wav_sum_n = 0;
    std::vector<int16_t> wav_samples;

    // Optional headless/GUI video + stereo PCM audio recorder (.avi native, .mp4/.mkv/.mov/.webm/.gif via ffmpeg)
    mindset_rec::VideoRecorder video_rec;
    if (!record_path.empty()) {
        if (!video_rec.start(record_path, FRAME_W, FRAME_H, wav_rate)) {
#ifdef USE_TRACE
            if (tfp) { tfp->close(); delete tfp; }
#endif
            return 1;
        }
        std::printf("Recording video: %s (%dx%d @ 59.94 fps, %d Hz stereo)\n",
                    record_path.c_str(), FRAME_W, FRAME_H, wav_rate);
    }

    int px = 0;
    int py = 0;
    bool prev_de = false;
    bool prev_vs = false;
    int frames_done = 0;
    uint16_t ps2_key_reg = 0;
#ifdef USE_SDL2
    int snap_index = 1;
    int rec_index = 1;
    uint32_t ps2_mouse_reg = 0;
    int input_cooldown = 0;
#endif
    auto emit_ps2_key = [&](uint16_t code9, bool pressed) {
        ps2_key_reg = static_cast<uint16_t>(((ps2_key_reg ^ 0x0400U) & 0x0400U) |
                                            ((pressed ? 1U : 0U) << 9) |
                                            (code9 & 0x01FFU));
        top.ps2_key = ps2_key_reg;
#ifdef USE_SDL2
        input_cooldown = 16;
#endif
    };
    // Staged Alt+<key> macro (0x078 = Sys Config/F11, 0x007 = Reset/F12)
    uint16_t alt_macro_key = 0;
    int alt_macro_stage = 0; // 0=idle, 1=press key, 2=release key, 3=release LAlt
    int alt_macro_timer = 0; // in 4096-clock ticks (~143 us/tick)
    bool setup_triggered = false;
    auto start_alt_macro = [&](uint16_t code9) {
        if (alt_macro_stage != 0) return;
        emit_ps2_key(0x011, true); // Press LAlt first so Mindset BIOS sets Alt modifier flag
        alt_macro_key = code9;
        alt_macro_stage = 1;
        alt_macro_timer = 150;     // ~21.5 ms
    };

    // In --gui mode with neither --cycles nor --frames, run indefinitely until window closes
    const bool unlimited = gui_mode && !cycles_explicit && (max_frames == 0);

    // If --frames was given without an explicit huge --cycles, ensure enough cycles
    if (max_frames > 0 && max_cycles < static_cast<uint64_t>(max_frames + 1) * 910ULL * 525ULL) {
        max_cycles = static_cast<uint64_t>(max_frames + 1) * 910ULL * 525ULL;
    }

    uint64_t cycles = 0;
#ifdef USE_SDL2
    bool sim_paused = false;
#ifdef USE_IMGUI
    mindset_imgui::UiState ui;
    ui.overlay_visible = enable_imgui;
    ui.bios_64k        = (top.dbg_bios_64k != 0);
    ui.ram_kb          = eff_ram_kb;
    ui.vram_kb         = eff_vram_kb;
    ui.composite_mode  = composite_mode;
    ui.ntsc_hue        = ntsc_hue;
    ui.stereo_en       = stereo_en;
    ui.rs232_en        = rs232_en;
    ui.sasi_en         = sasi_en;
    ui.cf_en           = cf_en;
    ui.sys_nvram_en    = sys_nvram_en;
    ui.cart_loaded[0]  = !cart_data[0].empty();
    ui.cart_loaded[1]  = !cart_data[1].empty();
    ui.cart_nvram_en[0] = cart_nvram_en[0];
    ui.cart_nvram_en[1] = cart_nvram_en[1];
    ui.nvram_path       = nvram_path;
    ui.cart_nvram_path[0] = cart_nvram_path[0];
    ui.cart_nvram_path[1] = cart_nvram_path[1];
    ui.log_io    = &log_io;
    ui.log_fdc   = &log_fdc;
    ui.log_pcb   = &log_pcb;
    ui.log_vdp   = &log_vdp;
    ui.log_gcp   = &log_gcp;
    ui.log_snd   = &log_snd;
    ui.log_rs232 = &log_rs232;
    ui.log_sasi  = &log_sasi;
    ui.log_cf    = &log_cf;
#endif

    auto present_gui = [&](const std::vector<uint8_t> &raw, bool completed) {
#ifdef USE_IMGUI
        ui.bios_64k        = (top.dbg_bios_64k != 0);
        ui.ram_kb          = (ram_cfg == 0) ? (ui.bios_64k ? 512 : 256) : ((ram_cfg == 2) ? 512 : 256);
        ui.vram_kb         = (vram_cfg == 0) ? (ui.bios_64k ? 128 : 32) : ((vram_cfg == 2) ? 128 : 32);
        ui.paused          = sim_paused;
        ui.cycles          = cycles;
        ui.frames          = frames_done;
        ui.fps             = sdl.last_fps();
        ui.mhz             = sdl.last_mhz();
        ui.cpu_halted      = (top.dbg_cpu_halted != 0);
        ui.last_io_addr    = top.dbg_last_io_addr;
        ui.last_io_data    = top.dbg_last_io_data;
        ui.led_red         = (top.led_red != 0);
        ui.led_yellow      = (top.led_yellow != 0);
        ui.led_green       = (top.led_green != 0);
        ui.led_fdd0        = (top.led_fdd0 != 0);
        ui.led_fdd1        = (top.led_fdd1 != 0);
        ui.led_hd          = (top.led_hd != 0);
        ui.mouse_grabbed   = sdl.is_mouse_grabbed();
        ui.composite_mode  = composite_mode;
        ui.ntsc_hue        = ntsc_hue;
        ui.audio_available = sdl.has_audio();
        ui.audio_rate      = sdl.audio_rate();
        ui.audio_muted     = sdl.audio_muted;
        ui.beeper_hz       = beeper_hz;
        ui.beeper_enabled  = (beeper_hz > 0);
        ui.mouse_port_a    = mouse_port_a;
        ui.fullscreen      = sdl.is_fullscreen();
        ui.recording       = video_rec.is_recording();
        ui.recorded_frames = video_rec.recorded_frames();
        ui.record_path     = video_rec.output_path();
        for (int d = 0; d < 2; ++d) {
            ui.floppy_path[d]  = floppy_path[d];
            ui.floppy_size[d]  = floppy_data[d].size();
            ui.floppy_ro[d]    = floppy_readonly[d];
            ui.floppy_dirty[d] = floppy_dirty[d];
            ui.floppy_imd[d]   = floppy_was_imd[d];
        }
        ui.hd_path  = hd_path;
        ui.hd_size  = hd_data.size();
        ui.hd_ro    = hd_readonly;
        ui.hd_dirty = hd_dirty;
        ui.cf_path  = cf_path;
        ui.cf_size  = cf_data.size();
        ui.cf_ro    = cf_readonly;
        ui.cf_dirty = cf_dirty;

        sdl.present_frame(prepare_display_fb(raw), completed, &ui);

        sim_paused      = ui.paused;
        sdl.audio_muted = ui.audio_muted;
        if (ui.beeper_changed) {
            ui.beeper_changed = false;
            beeper_hz = ui.beeper_enabled ? 2400 : 0;
            top.beeper_hz = static_cast<uint16_t>(beeper_hz);
            std::printf("On-board beeper: %s\n", beeper_hz > 0 ? "2400 Hz" : "Muted");
        }
        if (ui.mouse_port_changed) {
            ui.mouse_port_changed = false;
            mouse_port_a = ui.mouse_port_a;
            top.mouse_port_a = mouse_port_a ? 1 : 0;
            std::printf("Mouse port: %s\n", mouse_port_a ? "Port A (Joystick on B)" : "Port B (Joystick on A)");
        }
        if (ui.composite_changed) {
            ui.composite_changed = false;
            composite_mode = ui.composite_mode;
            std::printf("Video mode: %s\n", composite_mode ? "NTSC Composite" : "RGB");
        }
        if (ui.ntsc_hue_changed) {
            ui.ntsc_hue_changed = false;
            ntsc_hue = ui.ntsc_hue;
            ntsc_filter.configure(ntsc_hue);
        }
        if (ui.fullscreen_changed) {
            ui.fullscreen_changed = false;
            sdl.set_fullscreen(ui.fullscreen);
        }
        if (ui.req_reset)         { ui.req_reset = false;         sdl.reset_requested = true; }
        if (ui.req_alt_reset)     { ui.req_alt_reset = false;     sdl.alt_reset_requested = true; }
        if (ui.req_sys_config)    { ui.req_sys_config = false;    sdl.sys_config_requested = true; }
        if (ui.req_screenshot)    { ui.req_screenshot = false;    sdl.screenshot_requested = true; }
        if (ui.req_record_toggle) { ui.req_record_toggle = false; sdl.record_toggle_requested = true; }
        if (ui.req_swap_floppies) { ui.req_swap_floppies = false; sdl.swap_floppies_requested = true; }
        if (ui.req_quit)          { ui.req_quit = false;          sdl.quit_requested = true; }
#else
        sdl.present_frame(prepare_display_fb(raw), completed);
#endif
    };

    auto handle_gui_actions = [&]() {
        if (sdl.pause_toggle_requested) {
            sdl.pause_toggle_requested = false;
            sim_paused = !sim_paused;
            std::printf("Simulation %s\n", sim_paused ? "PAUSED" : "RESUMED");
        }
        if (sdl.overlay_toggle_requested) {
            sdl.overlay_toggle_requested = false;
#ifdef USE_IMGUI
            ui.overlay_visible = !ui.overlay_visible;
#endif
        }
        if (sdl.reset_requested) {
            sdl.reset_requested = false;
            top.reset = 1;
            for (int i = 0; i < 8; ++i) tick();
            top.reset = 0;
            tick();
            mount_floppies();
            sd_active_drv = -1;
            top.sd_ack = 0;
            px = 0;
            py = 0;
        }
        if (sdl.alt_reset_requested) {
            sdl.alt_reset_requested = false;
            start_alt_macro(0x007); // Alt + Reset (F12)
        }
        if (sdl.sys_config_requested) {
            sdl.sys_config_requested = false;
            start_alt_macro(0x078); // Alt + Sys Config (F11)
        }
        if (sdl.composite_toggle_requested) {
            sdl.composite_toggle_requested = false;
            composite_mode = !composite_mode;
            std::printf("Video mode: %s\n", composite_mode ? "NTSC Composite" : "RGB");
            present_gui(have_frame ? completed_fb : fb, false);
        }
        if (sdl.swap_floppies_requested && sd_active_drv < 0) {
            sdl.swap_floppies_requested = false;
            std::swap(floppy_data[0], floppy_data[1]);
            std::swap(floppy_path[0], floppy_path[1]);
            std::swap(floppy_readonly[0], floppy_readonly[1]);
            std::swap(floppy_dirty[0], floppy_dirty[1]);
            std::swap(floppy_was_imd[0], floppy_was_imd[1]);
            mount_floppies();
            std::printf("Swapped Floppy A <-> B:\n  Floppy A: %s (%zu bytes)\n  Floppy B: %s (%zu bytes)\n",
                        floppy_path[0].empty() ? "<empty>" : floppy_path[0].c_str(), floppy_data[0].size(),
                        floppy_path[1].empty() ? "<empty>" : floppy_path[1].c_str(), floppy_data[1].size());
        }
#ifdef USE_IMGUI
        if (ui.req_eject_floppy_drv >= 0 && ui.req_eject_floppy_drv < 2 && sd_active_drv < 0) {
            int d = ui.req_eject_floppy_drv;
            ui.req_eject_floppy_drv = -1;
            if (floppy_dirty[d] && !floppy_readonly[d] && !floppy_was_imd[d] && !floppy_path[d].empty()) {
                std::ofstream flf(floppy_path[d], std::ios::binary | std::ios::trunc);
                if (flf) {
                    flf.write(reinterpret_cast<const char *>(floppy_data[d].data()),
                              static_cast<std::streamsize>(floppy_data[d].size()));
                }
            }
            floppy_data[d].clear();
            floppy_path[d].clear();
            floppy_readonly[d] = false;
            floppy_dirty[d] = false;
            floppy_was_imd[d] = false;
            mount_floppies();
            ui.status_toast = std::string("Ejected Floppy ") + static_cast<char>('A' + d);
        }
        if (ui.req_mount_floppy_drv >= 0 && ui.req_mount_floppy_drv < 2 && sd_active_drv < 0) {
            int d = ui.req_mount_floppy_drv;
            std::string path = ui.req_mount_floppy_path;
            bool ro = ui.req_mount_floppy_ro;
            ui.req_mount_floppy_drv = -1;
            std::vector<uint8_t> raw_in, decoded;
            if (read_file(path, raw_in)) {
                if (floppy_dirty[d] && !floppy_readonly[d] && !floppy_was_imd[d] && !floppy_path[d].empty()) {
                    std::ofstream flf(floppy_path[d], std::ios::binary | std::ios::trunc);
                    if (flf) {
                        flf.write(reinterpret_cast<const char *>(floppy_data[d].data()),
                                  static_cast<std::streamsize>(floppy_data[d].size()));
                    }
                }
                bool was_imd = decode_imd_to_raw(raw_in, decoded);
                if (!was_imd) {
                    decoded = std::move(raw_in);
                    normalize_imdu_chess_img(decoded);
                }
                floppy_data[d]     = std::move(decoded);
                floppy_path[d]     = path;
                floppy_readonly[d] = ro;
                floppy_dirty[d]    = false;
                floppy_was_imd[d]  = was_imd;
                mount_floppies();
                ui.status_toast = std::string("Mounted Floppy ") + static_cast<char>('A' + d) + ": " + path;
                std::printf("Mounted Floppy %c: %s (%zu bytes%s, %s%s)\n",
                            'A' + d, path.c_str(), floppy_data[d].size(),
                            was_imd ? " decoded from IMD" : "",
                            describe_floppy_geom(floppy_data[d].size()),
                            ro ? ", read-only" : "");
            } else {
                ui.status_toast = "Error: cannot open " + path;
            }
        }
#endif
        if (sdl.screenshot_requested) {
            sdl.screenshot_requested = false;
            char snap_name[64];
            std::snprintf(snap_name, sizeof(snap_name), "mindset_snap_%04d.png", snap_index++);
            const auto &out_fb = prepare_display_fb(have_frame ? completed_fb : fb);
            if (write_png(snap_name, FRAME_W, FRAME_H, out_fb)) {
                std::printf("Saved screenshot: %s\n", snap_name);
            }
        }
        if (sdl.record_toggle_requested) {
            sdl.record_toggle_requested = false;
            if (video_rec.is_recording()) {
                const std::string stopped_path = video_rec.output_path();
                video_rec.stop();
#ifdef USE_IMGUI
                ui.status_toast = "Saved video: " + stopped_path;
#endif
            } else {
                char rec_name[64];
                std::snprintf(rec_name, sizeof(rec_name), "mindset_rec_%04d.avi", rec_index++);
                if (video_rec.start(rec_name, FRAME_W, FRAME_H, wav_rate)) {
                    std::printf("Recording video: %s (%dx%d @ 59.94 fps, %d Hz stereo)\n",
                                rec_name, FRAME_W, FRAME_H, wav_rate);
#ifdef USE_IMGUI
                    ui.status_toast = std::string("Recording video: ") + rec_name;
#endif
                }
            }
        }
    };
#endif

    for (; unlimited || cycles < max_cycles; ++cycles) {
        if ((cycles & 0xFFFULL) == 0) {
            // Trigger after POST completes (M1001 256 KB ~380 frames, Mindset II 512 KB ~299 frames)
            if (boot_to_setup && sys_nvram_en && !setup_triggered && frames_done >= 410) {
                setup_triggered = true;
                start_alt_macro(0x078); // Alt + Sys Config (F11)
            }
            if (alt_macro_stage > 0) {
                if (alt_macro_timer > 0) {
                    alt_macro_timer--;
                } else if (alt_macro_stage == 1) {
                    emit_ps2_key(alt_macro_key, true);
                    alt_macro_stage = 2;
                    alt_macro_timer = 150; // ~21.5 ms
                } else if (alt_macro_stage == 2) {
                    emit_ps2_key(alt_macro_key, false);
                    alt_macro_stage = 3;
                    alt_macro_timer = 60;  // ~8.6 ms
                } else {
                    emit_ps2_key(0x011, false);
                    alt_macro_stage = 0;
                }
            }
        }
#ifdef USE_SDL2
        if (gui_mode) {
            if ((cycles & 0xFFFULL) == 0) {
                sdl.poll_events();
                top.joystick_0 = sdl.read_joystick();
                if (sdl.consume_ui_dirty()) {
                    present_gui(have_frame ? completed_fb : fb, false);
                }
                handle_gui_actions();
                if (sdl.quit_requested) break;
                while (sim_paused && !sdl.quit_requested) {
                    sdl.poll_events();
                    handle_gui_actions();
                    present_gui(have_frame ? completed_fb : fb, false);
                    SDL_Delay(16);
                }
                if (sdl.quit_requested) break;
            }

            if (input_cooldown > 0) {
                input_cooldown--;
            } else {
                bool sent = false;
                if (sdl.pop_ps2_key(ps2_key_reg)) {
                    top.ps2_key = ps2_key_reg;
                    sent = true;
                }
                if (sdl.pop_ps2_mouse(ps2_mouse_reg, static_cast<uint8_t>(top.dbg_kbd_backlog))) {
                    top.ps2_mouse = ps2_mouse_reg;
                    sent = true;
                }
                if (sent) input_cooldown = 16;
            }

            if ((cycles & 0xFFFFULL) == 0) {
                if (sdl.should_present_periodic(33)) {
                    present_gui(have_frame ? completed_fb : fb, false);
                }
                sdl.update_title_if_due(
                    cycles,
                    top.led_red != 0, top.led_yellow != 0, top.led_green != 0,
                    top.led_fdd0 != 0, (top.led_fdd1 != 0) || (top.led_hd != 0),
                    composite_mode
                );
            }
        }
#endif

        // Service virtual drive SD requests (512-byte sectors: 0=A:, 1=B:, 2=HD C:, 3=CompactFlash)
        top.sd_buff_wr = 0;
        if (sd_active_drv < 0) {
            top.sd_ack = 0;
            top.cf_sd_ack = 0;
            const unsigned rd_req = top.sd_rd | (top.cf_sd_rd ? 8U : 0U);
            const unsigned wr_req = top.sd_wr | (top.cf_sd_wr ? 8U : 0U);
            for (int d = 0; d < 4; ++d) {
                if ((rd_req | wr_req) & (1U << d)) {
                    sd_active_drv = d;
                    sd_active_wr  = (wr_req & (1U << d)) != 0;
                    sd_active_lba = (d == 0) ? top.sd_lba0 : ((d == 1) ? top.sd_lba1 : ((d == 2) ? top.sd_lba2 : top.cf_sd_lba));
                    sd_byte_pos   = 0;
                    sd_wr_phase   = 0;
                    if (d == 3) top.cf_sd_ack = 1;
                    else        top.sd_ack    = (1U << d);
                    top.sd_buff_addr = 0;
                    if ((d < 2 && log_fdc) || (d == 2 && log_sasi) || (d == 3 && log_cf)) {
                        std::printf("[cyc %llu] %s SD %s drv=%c lba=%u\n",
                                    static_cast<unsigned long long>(cycles),
                                    (d == 3) ? "CF" : ((d == 2) ? "SASI" : "FDC"),
                                    sd_active_wr ? "WR" : "RD",
                                    'A' + d, sd_active_lba);
                    }
                    break;
                }
            }
        } else {
            size_t base = static_cast<size_t>(sd_active_lba) * 512ULL;
            auto &img = (sd_active_drv < 2) ? floppy_data[sd_active_drv]
                      : ((sd_active_drv == 2) ? hd_data : cf_data);
            if (!sd_active_wr) {
                if (sd_byte_pos < 512) {
                    top.sd_buff_addr = static_cast<uint16_t>(sd_byte_pos);
                    top.sd_buff_dout = (base + sd_byte_pos < img.size()) ? img[base + sd_byte_pos] : 0;
                    top.sd_buff_wr   = 1;
                    sd_byte_pos++;
                } else {
                    top.sd_ack = 0;
                    top.cf_sd_ack = 0;
                    sd_active_drv = -1;
                }
            } else {
                if (sd_byte_pos < 512) {
                    if (sd_wr_phase == 0) {
                        top.sd_buff_addr = static_cast<uint16_t>(sd_byte_pos);
                        sd_wr_phase = 1;
                    } else {
                        uint8_t val = (sd_active_drv == 0) ? top.sd_buff_din0
                                    : ((sd_active_drv == 1) ? top.sd_buff_din1
                                    : ((sd_active_drv == 2) ? top.sd_buff_din2 : top.cf_sd_buff_din));
                        if (base + sd_byte_pos < img.size()) {
                            img[base + sd_byte_pos] = val;
                            if (sd_active_drv < 2)
                                floppy_dirty[sd_active_drv] = true;
                            else if (sd_active_drv == 2)
                                hd_dirty = true;
                            else
                                cf_dirty = true;
                        }
                        sd_byte_pos++;
                        sd_wr_phase = 0;
                    }
                } else {
                    top.sd_ack = 0;
                    top.cf_sd_ack = 0;
                    sd_active_drv = -1;
                }
            }
        }

        if ((cycles & 0xFFFULL) == 0) {
            rs232_bridge.poll_network();
        }
        {
            uint8_t rxd = 1, cts = 0, dsr = 0;
            rs232_bridge.tick(top.uart_txd, top.uart_rts, top.uart_dtr, rxd, cts, dsr);
            top.uart_rxd = rxd;
            top.uart_cts = cts;
            top.uart_dsr = dsr;
        }

        tick();

#ifdef USE_SDL2
        if (gui_mode) {
            sdl.push_audio_tick(static_cast<int16_t>(top.audio_l),
                                static_cast<int16_t>(top.audio_r));
        }
#endif
        if (video_rec.is_recording()) {
            video_rec.push_audio_tick(static_cast<int16_t>(top.audio_l),
                                      static_cast<int16_t>(top.audio_r));
        }
        if (record_wav) {
            wav_sum_l += static_cast<int16_t>(top.audio_l);
            wav_sum_r += static_cast<int16_t>(top.audio_r);
            wav_sum_n++;
            wav_phase += static_cast<uint64_t>(wav_rate) * CLK_SYS_DEN;
            if (wav_phase >= CLK_SYS_NUM) {
                wav_phase -= CLK_SYS_NUM;
                wav_samples.push_back(static_cast<int16_t>(wav_sum_l / wav_sum_n));
                wav_samples.push_back(static_cast<int16_t>(wav_sum_r / wav_sum_n));
                wav_sum_l = 0;
                wav_sum_r = 0;
                wav_sum_n = 0;
            }
        }

        if (log_io || log_fdc || log_pcb || log_vdp || log_snd || log_rs232 || log_sasi || log_cf) {
            uint16_t addr = top.dbg_last_io_addr;
            bool is_fdc = (addr >= 0x8050 && addr <= 0x8063);
            bool is_pcb = (addr >= 0xFF00);
            bool is_vdp = (addr >= 0x8320 && addr <= 0x8323);
            bool is_snd = ((addr >= 0x82A0 && addr <= 0x82A3) || (addr >= 0x8080 && addr <= 0x80BF));
            bool is_rs232 = (addr >= 0x80C0 && addr <= 0x80FF);
            bool is_sasi = (addr >= 0x8100 && addr <= 0x813F);
            bool is_cf = (addr >= 0x8180 && addr <= 0x81BF);
            if (top.dbg_io_wr && (log_io || (log_fdc && is_fdc) || (log_pcb && is_pcb) || (log_vdp && is_vdp) || (log_snd && is_snd) || (log_rs232 && is_rs232) || (log_sasi && is_sasi) || (log_cf && is_cf))) {
                std::printf("[cyc %llu] %s WR [%04X] = %04X\n",
                            static_cast<unsigned long long>(cycles),
                            is_pcb ? "PCB" : (is_fdc ? "FDC" : (is_vdp ? "VDP" : (is_snd ? "SND" : (is_rs232 ? "RS232" : (is_sasi ? "SASI" : (is_cf ? "CF" : "IO")))))),
                            addr, top.dbg_last_io_data);
            } else if (top.dbg_io_rd && (log_io || (log_fdc && is_fdc && addr != 0x8060 && addr != 0x8054) || (log_pcb && is_pcb) || (log_snd && is_snd) || (log_rs232 && is_rs232) || (log_sasi && is_sasi && addr != 0x8110) || (log_cf && is_cf && addr != 0x8180 && addr != 0x818E))) {
                if (is_pcb) {
                    std::printf("[cyc %llu] PCB RD [%04X] -> %04X\n",
                                static_cast<unsigned long long>(cycles),
                                addr, top.dbg_last_io_data);
                } else {
                    std::printf("[cyc %llu] %s RD [%04X]\n",
                                static_cast<unsigned long long>(cycles),
                                is_fdc ? "FDC" : (is_snd ? "SND" : (is_rs232 ? "RS232" : (is_sasi ? "SASI" : (is_cf ? "CF" : "IO")))),
                                addr);
                }
            }
        }

        // Capture progressive RGB frame
        if (top.ce_pix) {
            bool de = top.vga_de != 0;
            bool vs = top.vga_vs != 0;
            if (vs && !prev_vs) {
                if (py >= FRAME_H) {
                    completed_fb = fb;
                    have_frame = true;
                    frames_done++;
                    if (video_rec.is_recording()) {
                        video_rec.push_frame(prepare_display_fb(completed_fb));
                    }
#ifdef USE_SDL2
                    if (gui_mode) {
                        present_gui(completed_fb, true);
                    }
#endif
                }
                px = 0;
                py = 0;
            }
            if (de) {
                if (px < FRAME_W && py < FRAME_H) {
                    size_t idx = (static_cast<size_t>(py) * FRAME_W + px) * 3;
                    fb[idx + 0] = top.vga_r;
                    fb[idx + 1] = top.vga_g;
                    fb[idx + 2] = top.vga_b;
                }
                px++;
            } else if (prev_de) {
                px = 0;
                py++;
            }
            prev_de = de;
            prev_vs = vs;
        }

        if (stop_on_hlt && top.dbg_cpu_halted) {
            std::printf("CPU halted at cycle %llu\n", static_cast<unsigned long long>(cycles));
            break;
        }
        if (max_frames > 0 && frames_done >= max_frames) {
            break;
        }
    }

    const int final_halted = static_cast<int>(top.dbg_cpu_halted);

#ifdef USE_SDL2
    if (gui_mode) {
        sdl.flush_audio();
        sdl.shutdown();
    }
#endif

    for (int d = 0; d < 2; ++d) {
        if (floppy_dirty[d] && !floppy_readonly[d] && !floppy_path[d].empty()) {
            if (floppy_was_imd[d]) {
                std::printf("Note: Floppy %c was decoded from ImageDisk .IMD (%s); skipping write-back to preserve .IMD archive.\n",
                            'A' + d, floppy_path[d].c_str());
            } else {
                std::ofstream flf(floppy_path[d], std::ios::binary | std::ios::trunc);
                if (flf) {
                    flf.write(reinterpret_cast<const char *>(floppy_data[d].data()),
                              static_cast<std::streamsize>(floppy_data[d].size()));
                    std::printf("Saved modified Floppy %c: %s (%zu bytes)\n",
                                'A' + d, floppy_path[d].c_str(), floppy_data[d].size());
                } else {
                    std::cerr << "Warning: failed to write back modified Floppy "
                              << static_cast<char>('A' + d) << " image: " << floppy_path[d] << "\n";
                }
            }
        }
    }

    if (hd_dirty && !hd_readonly && !hd_path.empty()) {
        std::ofstream hdf(hd_path, std::ios::binary | std::ios::trunc);
        if (hdf) {
            hdf.write(reinterpret_cast<const char *>(hd_data.data()),
                      static_cast<std::streamsize>(hd_data.size()));
            std::printf("Saved modified SASI Hard Disk C: %s (%zu bytes)\n",
                        hd_path.c_str(), hd_data.size());
        } else {
            std::cerr << "Warning: failed to write back modified HD image: " << hd_path << "\n";
        }
    }

    if (cf_dirty && !cf_path.empty()) {
        std::ofstream cff(cf_path, std::ios::binary | std::ios::trunc);
        if (cff && cff.write(reinterpret_cast<const char *>(cf_data.data()),
                             static_cast<std::streamsize>(cf_data.size()))) {
            std::printf("Saved modified CompactFlash card: %s (%zu bytes)\n",
                        cf_path.c_str(), cf_data.size());
        } else {
            std::cerr << "Warning: failed to write back modified CompactFlash image: " << cf_path << "\n";
        }
    }

    if (sys_nvram_en && !nvram_path.empty()) {
        uint8_t nvram_out[32];
        for (uint8_t i = 0; i < 32; ++i) {
            top.sys_nvram_raddr = i;
            top.eval();
            nvram_out[i] = top.sys_nvram_rdata;
        }
        std::ofstream nvf(nvram_path, std::ios::binary | std::ios::trunc);
        if (nvf) {
            nvf.write(reinterpret_cast<const char *>(nvram_out), 32);
            std::printf("Saved System NVRAM: %s (32 bytes, cfg=0x%02X, pos=0x%02X)\n",
                        nvram_path.c_str(), nvram_out[0x1D], nvram_out[0x1E]);
        } else {
            std::cerr << "Warning: failed to write System NVRAM file: " << nvram_path << "\n";
        }
    }

    if (!cart_nvram_path[0].empty() || !cart_nvram_path[1].empty()) {
        top.reset = 1;
        top.cart_nv_rd_en = 1;
        for (int c = 0; c < 2; ++c) {
            if (cart_nvram_path[c].empty()) continue;
            if (cart_data[c].size() > 65536ULL) continue;
            const bool is_hybrid = !cart_data[c].empty();
            const size_t nv_sz = is_hybrid ? 4096ULL : ((c == 0) ? 65536ULL : 32768ULL);
            const uint8_t sel = static_cast<uint8_t>((c * 2) + (is_hybrid ? 1 : 0));
            top.cart_nv_rd_sel = sel;
            std::vector<uint8_t> out(nv_sz);
            for (size_t addr = 0; addr < nv_sz; ++addr) {
                top.cart_nv_rd_addr = static_cast<uint16_t>(addr);
                tick();
                out[addr] = top.cart_nv_rd_data;
            }
            std::ofstream cnv(cart_nvram_path[c], std::ios::binary | std::ios::trunc);
            if (cnv) {
                cnv.write(reinterpret_cast<const char *>(out.data()),
                          static_cast<std::streamsize>(out.size()));
                std::printf("Saved Cart %d %s NVRAM: %s (%zu bytes)\n",
                            c + 1, is_hybrid ? "hybrid" : "pure",
                            cart_nvram_path[c].c_str(), out.size());
            } else {
                std::cerr << "Warning: failed to write Cart " << (c + 1)
                          << " NVRAM file: " << cart_nvram_path[c] << "\n";
            }
        }
        top.cart_nv_rd_en = 0;
    }

    if (!screenshot_path.empty()) {
        const auto &out_fb = prepare_display_fb(have_frame ? completed_fb : fb);
        if (!write_png(screenshot_path, FRAME_W, FRAME_H, out_fb)) {
#ifdef USE_TRACE
            if (tfp) { tfp->close(); delete tfp; }
#endif
            return 1;
        }
        std::printf("Saved screenshot: %s (%dx%d, %s, frames=%d)\n",
                    screenshot_path.c_str(), FRAME_W, FRAME_H,
                    composite_mode ? "NTSC" : "RGB", frames_done);
    }

    if (record_wav) {
        if (!write_wav(wav_path, wav_rate, wav_samples)) {
#ifdef USE_TRACE
            if (tfp) { tfp->close(); delete tfp; }
#endif
            return 1;
        }
        std::printf("Saved audio WAV: %s (%zu stereo frames @ %d Hz)\n",
                    wav_path.c_str(), wav_samples.size() / 2U, wav_rate);
    }

    if (video_rec.is_recording()) {
        if (!video_rec.stop()) {
#ifdef USE_TRACE
            if (tfp) { tfp->close(); delete tfp; }
#endif
            return 1;
        }
    }

#ifdef USE_TRACE
    if (tfp) {
        tfp->close();
        delete tfp;
    }
#endif

    std::printf("Simulation finished: %llu cycles, %d frames, halted=%d\n",
                static_cast<unsigned long long>(cycles), frames_done, final_halted);
    return 0;
}
