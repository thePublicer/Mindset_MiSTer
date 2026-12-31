//============================================================================
//  1984 Mindset Personal Computer - Optional NTSC Composite Preview Filter
//  Simulates Mindset's 14.318181 MHz (4x f_sc) composite NTSC encoder/decoder
//  and CRT gamma/pedestal response for authentic artifact colors (e.g. Vyper).
//  Zero external dependencies (C++17 standard library only).
//============================================================================
#pragma once

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <vector>

namespace mindset_ntsc {

class CompositeFilter {
public:
    explicit CompositeFilter(float hue_deg = 0.0f, float gamma = 1.9f, float black_pedestal = 0.10f) {
        configure(hue_deg, gamma, black_pedestal);
    }

    void configure(float hue_deg, float gamma = 1.9f, float black_pedestal = 0.10f) {
        // Precompute linear 8-bit RGB -> CRT/composite luminance LUT
        for (int v = 0; v < 256; ++v) {
            float x = static_cast<float>(v) / 255.0f;
            x = (x - black_pedestal) / (1.0f - black_pedestal);
            if (x < 0.0f) x = 0.0f;
            dac_lut_[v] = std::pow(x, gamma);
        }

        // Base subcarrier phase at the picture's left edge is 248 deg, fitted to a
        // real Mindset NTSC composite capture of Vyper (245-250 deg across palettes).
        // Counting phase from left_x keeps artifact hues steady when a game shakes
        // screen position (wreg=3). At 14.318181 MHz: 90 deg/640px, 180 deg/320px.
        constexpr float PI = 3.14159265358979323846f;
        const float phi0 = (248.0f + hue_deg) * (PI / 180.0f);
        for (int k = 0; k < 4; ++k) {
            const float ang = static_cast<float>(k) * (PI * 0.5f) + phi0;
            cos_tab_[k] = std::cos(ang);
            sin_tab_[k] = std::sin(ang);
        }
    }

    void apply(int w, int h, const std::vector<uint8_t> &src_rgb, std::vector<uint8_t> &dst_rgb, int left_x = 0) const {
        dst_rgb.resize(static_cast<size_t>(w) * static_cast<size_t>(h) * 3U);
        if (w <= 0 || h <= 0) return;

        comp_.resize(static_cast<size_t>(w) + 6U);
        ic_.resize(static_cast<size_t>(w) + 6U);
        qc_.resize(static_cast<size_t>(w) + 6U);

        for (int y = 0; y < h; ++y) {
            const uint8_t *src_row = &src_rgb[static_cast<size_t>(y) * static_cast<size_t>(w) * 3U];
            uint8_t *dst_row = &dst_rgb[static_cast<size_t>(y) * static_cast<size_t>(w) * 3U];

            // 1) Encode RGB scanline into 1D NTSC composite signal at 4 * f_sc
            for (int x = 0; x < w; ++x) {
                const float r = dac_lut_[src_row[x * 3 + 0]];
                const float g = dac_lut_[src_row[x * 3 + 1]];
                const float b = dac_lut_[src_row[x * 3 + 2]];

                const float yy =  0.299f * r + 0.587f * g + 0.114f * b;
                const float ii =  0.596f * r - 0.274f * g - 0.322f * b;
                const float qq =  0.211f * r - 0.523f * g + 0.312f * b;

                const int ph   = (x - left_x) & 3;
                const float cs = cos_tab_[ph];
                const float sn = sin_tab_[ph];
                const float c  = yy + ii * cs + qq * sn;

                const int p = x + 3;
                comp_[p] = c;
                ic_[p]   = 2.0f * c * cs;
                qc_[p]   = 2.0f * c * sn;
            }

            // Clamp-pad 3 samples on each edge for symmetric FIR window
            for (int k = 0; k < 3; ++k) {
                comp_[k] = comp_[3];
                ic_[k]   = ic_[3];
                qc_[k]   = qc_[3];
                comp_[w + 3 + k] = comp_[w + 2];
                ic_[w + 3 + k]   = ic_[w + 2];
                qc_[w + 3 + k]   = qc_[w + 2];
            }

            // 2) Demodulate Y, I, Q with exact-null FIR filters:
            //    Y: [1, 2, 2, 2, 1] / 8        (exact zero at f_sc and 2*f_sc, crisp luma)
            //    I,Q: [1, 2, 3, 4, 3, 2, 1]/16 (exact zero at f_sc and 2*f_sc, smooth chroma)
            for (int x = 0; x < w; ++x) {
                const int p = x + 3;
                const float yy = (comp_[p - 2] + 2.0f * comp_[p - 1] + 2.0f * comp_[p] +
                                  2.0f * comp_[p + 1] + comp_[p + 2]) * 0.125f;
                const float ii = (ic_[p - 3] + 2.0f * ic_[p - 2] + 3.0f * ic_[p - 1] + 4.0f * ic_[p] +
                                  3.0f * ic_[p + 1] + 2.0f * ic_[p + 2] + ic_[p + 3]) * 0.0625f;
                const float qq = (qc_[p - 3] + 2.0f * qc_[p - 2] + 3.0f * qc_[p - 1] + 4.0f * qc_[p] +
                                  3.0f * qc_[p + 1] + 2.0f * qc_[p + 2] + qc_[p + 3]) * 0.0625f;

                const float r = yy + 0.956f * ii + 0.621f * qq;
                const float g = yy - 0.272f * ii - 0.647f * qq;
                const float b = yy - 1.106f * ii + 1.703f * qq;

                dst_row[x * 3 + 0] = clamp_u8(r);
                dst_row[x * 3 + 1] = clamp_u8(g);
                dst_row[x * 3 + 2] = clamp_u8(b);
            }
        }
    }

private:
    static inline uint8_t clamp_u8(float v) {
        if (v <= 0.0f) return 0;
        if (v >= 1.0f) return 255;
        return static_cast<uint8_t>(v * 255.0f + 0.5f);
    }

    float dac_lut_[256] = {};
    float cos_tab_[4]   = {};
    float sin_tab_[4]   = {};
    mutable std::vector<float> comp_;
    mutable std::vector<float> ic_;
    mutable std::vector<float> qc_;
};

} // namespace mindset_ntsc
