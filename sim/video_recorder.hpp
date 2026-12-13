//============================================================================
//  1984 Mindset Personal Computer - Video + Audio Recorder for Vmindset_top
//  Zero-dependency RIFF AVI 1.0 writer (24-bit BI_RGB video + 16-bit stereo
//  PCM audio locked to the exact 315/11 MHz system clock / 59.94 fps NTSC).
//  Optional automatic ffmpeg transcode when output ends in .mp4/.mkv/.mov/.webm/.gif.
//  Cross-platform: Linux, macOS, Windows MSYS2 UCRT64.
//============================================================================
#pragma once

#include <algorithm>
#include <cctype>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <iostream>
#include <string>
#include <vector>

#ifdef _WIN32
#include <process.h>
#else
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>
#endif

namespace mindset_rec {

class VideoRecorder {
public:
    static constexpr uint64_t CLK_SYS_NUM = 315000000ULL;
    static constexpr uint64_t CLK_SYS_DEN = 11ULL;
    static constexpr uint32_t FPS_NUM     = 60000U;
    static constexpr uint32_t FPS_DEN     = 1001U;
    // Stay safely under 4 GiB RIFF/AVI 1.0 32-bit offset limit
    static constexpr uint64_t MAX_AVI_BYTES = 3900000000ULL;

    ~VideoRecorder() {
        if (active_) {
            stop();
        }
    }

    bool start(const std::string &path, int width, int height, int audio_rate = 48000) {
        if (active_) stop();
        if (path.empty() || width <= 0 || height <= 0) return false;

        final_path_  = path;
        ext_lower_   = get_ext_lower(path);
        need_ffmpeg_ = (ext_lower_ == ".mp4" || ext_lower_ == ".mkv" ||
                        ext_lower_ == ".mov" || ext_lower_ == ".webm" ||
                        ext_lower_ == ".gif");
        avi_path_    = need_ffmpeg_ ? (path + ".tmp.avi") : path;

        width_      = width;
        height_     = height;
        audio_rate_ = (audio_rate > 0) ? audio_rate : 48000;
        frame_bytes_ = static_cast<uint32_t>(width_) * static_cast<uint32_t>(height_) * 3U;

        file_.open(avi_path_, std::ios::binary | std::ios::trunc);
        if (!file_) {
            std::cerr << "Error: cannot open video output: " << avi_path_ << "\n";
            return false;
        }

        bgr_buf_.resize(frame_bytes_);
        idx_.clear();
        audio_pending_.clear();
        audio_phase_        = 0;
        audio_sum_l_        = 0;
        audio_sum_r_        = 0;
        audio_sum_n_        = 0;
        video_frames_       = 0;
        total_audio_frames_ = 0;
        limit_reached_      = false;

        write_headers();
        if (!file_) {
            std::cerr << "Error: failed to write AVI header: " << avi_path_ << "\n";
            file_.close();
            return false;
        }

        active_ = true;
        return true;
    }

    inline void push_audio_tick(int16_t l, int16_t r) {
        if (!active_) return;
        audio_sum_l_ += l;
        audio_sum_r_ += r;
        audio_sum_n_++;
        audio_phase_ += static_cast<uint64_t>(audio_rate_) * CLK_SYS_DEN;
        if (audio_phase_ >= CLK_SYS_NUM) {
            audio_phase_ -= CLK_SYS_NUM;
            audio_pending_.push_back(static_cast<int16_t>(audio_sum_l_ / audio_sum_n_));
            audio_pending_.push_back(static_cast<int16_t>(audio_sum_r_ / audio_sum_n_));
            audio_sum_l_ = 0;
            audio_sum_r_ = 0;
            audio_sum_n_ = 0;
        }
    }

    // Push one completed top-down RGB24 frame (width * height * 3 bytes)
    bool push_frame(const std::vector<uint8_t> &rgb) {
        if (!active_) return false;
        if (rgb.size() < frame_bytes_) return false;

        const uint64_t audio_bytes = static_cast<uint64_t>(audio_pending_.size()) * sizeof(int16_t);
        const uint64_t idx_bytes   = (static_cast<uint64_t>(idx_.size()) + 2ULL) * 16ULL + 8ULL;
        const uint64_t projected   = static_cast<uint64_t>(file_.tellp()) + 8ULL + frame_bytes_ +
                                     (audio_bytes > 0 ? (8ULL + audio_bytes) : 0ULL) + idx_bytes;
        if (projected >= MAX_AVI_BYTES) {
            std::printf("Video recording reached 4 GiB AVI limit; finalizing %s\n",
                        final_path_.c_str());
            limit_reached_ = true;
            stop();
            return false;
        }

        // Convert top-down RGB24 -> bottom-up BGR24 (BI_RGB)
        const size_t row_bytes = static_cast<size_t>(width_) * 3U;
        for (int y = 0; y < height_; ++y) {
            const uint8_t *src = &rgb[static_cast<size_t>(height_ - 1 - y) * row_bytes];
            uint8_t       *dst = &bgr_buf_[static_cast<size_t>(y) * row_bytes];
            for (int x = 0; x < width_; ++x) {
                dst[0] = src[2];
                dst[1] = src[1];
                dst[2] = src[0];
                src += 3;
                dst += 3;
            }
        }

        write_movi_chunk("00dc", bgr_buf_.data(), frame_bytes_);
        video_frames_++;

        if (!audio_pending_.empty()) {
            const uint32_t abytes = static_cast<uint32_t>(audio_pending_.size() * sizeof(int16_t));
            write_movi_chunk("01wb", reinterpret_cast<const uint8_t *>(audio_pending_.data()), abytes);
            total_audio_frames_ += static_cast<uint32_t>(audio_pending_.size() / 2U);
            audio_pending_.clear();
        }

        return static_cast<bool>(file_);
    }

    bool stop() {
        if (!active_) return true;
        active_ = false;

        // Flush any trailing audio samples
        if (!audio_pending_.empty()) {
            const uint32_t abytes = static_cast<uint32_t>(audio_pending_.size() * sizeof(int16_t));
            write_movi_chunk("01wb", reinterpret_cast<const uint8_t *>(audio_pending_.data()), abytes);
            total_audio_frames_ += static_cast<uint32_t>(audio_pending_.size() / 2U);
            audio_pending_.clear();
        }

        const uint64_t movi_end = static_cast<uint64_t>(file_.tellp());
        const uint32_t movi_size = static_cast<uint32_t>(movi_end - (movi_list_pos_ + 8ULL));

        // Write idx1 index chunk
        const uint32_t idx_size = static_cast<uint32_t>(idx_.size() * 16U);
        write_fourcc("idx1");
        write_u32(idx_size);
        for (const auto &e : idx_) {
            file_.write(e.ckid, 4);
            write_u32(e.flags);
            write_u32(e.offset);
            write_u32(e.length);
        }

        const uint64_t file_end = static_cast<uint64_t>(file_.tellp());
        const uint32_t riff_size = static_cast<uint32_t>(file_end - 8ULL);

        // Patch RIFF / header / movi sizes
        patch_u32(4ULL, riff_size);
        patch_u32(avih_total_frames_pos_, video_frames_);
        patch_u32(strh0_length_pos_, video_frames_);
        patch_u32(strh1_length_pos_, total_audio_frames_);
        patch_u32(movi_list_pos_ + 4ULL, movi_size);

        file_.flush();
        const bool ok = static_cast<bool>(file_);
        file_.close();

        if (!ok) {
            std::cerr << "Error: failed while finalizing video file: " << avi_path_ << "\n";
            return false;
        }

        if (need_ffmpeg_) {
            if (transcode_with_ffmpeg()) {
                std::remove(avi_path_.c_str());
                std::printf("Saved video: %s (%ux%u, %u frames @ 59.94 fps, %u audio frames @ %d Hz)\n",
                            final_path_.c_str(), width_, height_, video_frames_,
                            total_audio_frames_, audio_rate_);
                return true;
            } else {
                const std::string fallback = final_path_ + ".avi";
                std::rename(avi_path_.c_str(), fallback.c_str());
                std::cerr << "Warning: ffmpeg transcode failed or ffmpeg not found; kept raw AVI at: "
                          << fallback << "\n";
                return true;
            }
        }

        std::printf("Saved video: %s (%ux%u, %u frames @ 59.94 fps, %u audio frames @ %d Hz)\n",
                    final_path_.c_str(), width_, height_, video_frames_,
                    total_audio_frames_, audio_rate_);
        return true;
    }

    bool is_recording() const { return active_; }
    uint32_t recorded_frames() const { return video_frames_; }
    const std::string &output_path() const { return final_path_; }
    bool limit_reached() const { return limit_reached_; }

private:
    struct IdxEntry {
        char     ckid[4];
        uint32_t flags;
        uint32_t offset;
        uint32_t length;
    };

    static std::string get_ext_lower(const std::string &path) {
        const size_t dot = path.find_last_of('.');
        const size_t sep = path.find_last_of("/\\");
        if (dot == std::string::npos || (sep != std::string::npos && dot < sep)) {
            return "";
        }
        std::string ext = path.substr(dot);
        for (char &c : ext) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
        return ext;
    }

    void write_fourcc(const char cc[4]) {
        file_.write(cc, 4);
    }

    void write_u16(uint16_t v) {
        uint8_t b[2] = {static_cast<uint8_t>(v & 0xFFU), static_cast<uint8_t>((v >> 8) & 0xFFU)};
        file_.write(reinterpret_cast<const char *>(b), 2);
    }

    void write_u32(uint32_t v) {
        uint8_t b[4] = {
            static_cast<uint8_t>(v & 0xFFU),
            static_cast<uint8_t>((v >> 8) & 0xFFU),
            static_cast<uint8_t>((v >> 16) & 0xFFU),
            static_cast<uint8_t>((v >> 24) & 0xFFU)
        };
        file_.write(reinterpret_cast<const char *>(b), 4);
    }

    void patch_u32(uint64_t pos, uint32_t v) {
        file_.seekp(static_cast<std::streamoff>(pos), std::ios::beg);
        write_u32(v);
    }

    void write_movi_chunk(const char ckid[4], const uint8_t *data, uint32_t len) {
        const uint64_t pos = static_cast<uint64_t>(file_.tellp());
        // Offset in idx1 is relative to the 'movi' fourcc (at movi_list_pos_ + 8)
        const uint32_t rel_off = static_cast<uint32_t>(pos - (movi_list_pos_ + 8ULL));

        IdxEntry e;
        std::memcpy(e.ckid, ckid, 4);
        e.flags  = 0x00000010U; // AVIIF_KEYFRAME
        e.offset = rel_off;
        e.length = len;
        idx_.push_back(e);

        write_fourcc(ckid);
        write_u32(len);
        if (len > 0) {
            file_.write(reinterpret_cast<const char *>(data), static_cast<std::streamsize>(len));
        }
        if (len & 1U) {
            const char pad = 0;
            file_.write(&pad, 1);
        }
    }

    void write_headers() {
        const uint32_t audio_byte_rate = static_cast<uint32_t>(audio_rate_) * 4U;
        const uint32_t max_bps         = frame_bytes_ * 60U + audio_byte_rate;

        // RIFF header
        write_fourcc("RIFF");
        write_u32(0U); // patched on stop()
        write_fourcc("AVI ");

        // LIST 'hdrl'
        write_fourcc("LIST");
        const uint64_t hdrl_size_pos = static_cast<uint64_t>(file_.tellp());
        write_u32(0U);
        const uint64_t hdrl_start = static_cast<uint64_t>(file_.tellp());
        write_fourcc("hdrl");

        // 'avih' (56 bytes)
        write_fourcc("avih");
        write_u32(56U);
        write_u32(16683U);      // dwMicroSecPerFrame (1001/60000 s)
        write_u32(max_bps);     // dwMaxBytesPerSec
        write_u32(0U);          // dwPaddingGranularity
        write_u32(0x00000110U); // AVIF_HASINDEX | AVIF_ISINTERLEAVED
        avih_total_frames_pos_ = static_cast<uint64_t>(file_.tellp());
        write_u32(0U);          // dwTotalFrames (patched)
        write_u32(0U);          // dwInitialFrames
        write_u32(2U);          // dwStreams (video + audio)
        write_u32(frame_bytes_);// dwSuggestedBufferSize
        write_u32(static_cast<uint32_t>(width_));
        write_u32(static_cast<uint32_t>(height_));
        write_u32(0U); write_u32(0U); write_u32(0U); write_u32(0U);

        // Stream 0: LIST 'strl' (Video)
        write_fourcc("LIST");
        const uint64_t strl0_size_pos = static_cast<uint64_t>(file_.tellp());
        write_u32(0U);
        const uint64_t strl0_start = static_cast<uint64_t>(file_.tellp());
        write_fourcc("strl");

        // 'strh' (56 bytes)
        write_fourcc("strh");
        write_u32(56U);
        write_fourcc("vids");
        write_fourcc("DIB ");
        write_u32(0U);          // dwFlags
        write_u16(0U);          // wPriority
        write_u16(0U);          // wLanguage
        write_u32(0U);          // dwInitialFrames
        write_u32(FPS_DEN);     // dwScale (1001)
        write_u32(FPS_NUM);     // dwRate  (60000)
        write_u32(0U);          // dwStart
        strh0_length_pos_ = static_cast<uint64_t>(file_.tellp());
        write_u32(0U);          // dwLength (patched)
        write_u32(frame_bytes_);// dwSuggestedBufferSize
        write_u32(0xFFFFFFFFU); // dwQuality
        write_u32(0U);          // dwSampleSize
        write_u16(0U);
        write_u16(0U);
        write_u16(static_cast<uint16_t>(width_));
        write_u16(static_cast<uint16_t>(height_));

        // 'strf' BITMAPINFOHEADER (40 bytes)
        write_fourcc("strf");
        write_u32(40U);
        write_u32(40U);         // biSize
        write_u32(static_cast<uint32_t>(width_));
        write_u32(static_cast<uint32_t>(height_));
        write_u16(1U);          // biPlanes
        write_u16(24U);         // biBitCount
        write_u32(0U);          // biCompression = BI_RGB
        write_u32(frame_bytes_);// biSizeImage
        write_u32(0U);          // biXPelsPerMeter
        write_u32(0U);          // biYPelsPerMeter
        write_u32(0U);          // biClrUsed
        write_u32(0U);          // biClrImportant

        const uint64_t strl0_end = static_cast<uint64_t>(file_.tellp());
        patch_u32(strl0_size_pos, static_cast<uint32_t>(strl0_end - strl0_start));
        file_.seekp(static_cast<std::streamoff>(strl0_end), std::ios::beg);

        // Stream 1: LIST 'strl' (Audio)
        write_fourcc("LIST");
        const uint64_t strl1_size_pos = static_cast<uint64_t>(file_.tellp());
        write_u32(0U);
        const uint64_t strl1_start = static_cast<uint64_t>(file_.tellp());
        write_fourcc("strl");

        // 'strh' (56 bytes)
        write_fourcc("strh");
        write_u32(56U);
        write_fourcc("auds");
        write_u32(0U);          // fccHandler = 0 (PCM)
        write_u32(0U);          // dwFlags
        write_u16(0U);          // wPriority
        write_u16(0U);          // wLanguage
        write_u32(0U);          // dwInitialFrames
        write_u32(1U);          // dwScale
        write_u32(static_cast<uint32_t>(audio_rate_)); // dwRate
        write_u32(0U);          // dwStart
        strh1_length_pos_ = static_cast<uint64_t>(file_.tellp());
        write_u32(0U);          // dwLength (patched)
        write_u32((audio_byte_rate / 30U) & ~3U); // dwSuggestedBufferSize
        write_u32(0xFFFFFFFFU); // dwQuality
        write_u32(4U);          // dwSampleSize (2 ch * 16-bit)
        write_u16(0U); write_u16(0U); write_u16(0U); write_u16(0U);

        // 'strf' WAVEFORMATEX (16 bytes PCM)
        write_fourcc("strf");
        write_u32(16U);
        write_u16(1U);          // wFormatTag = WAVE_FORMAT_PCM
        write_u16(2U);          // nChannels = 2 (stereo)
        write_u32(static_cast<uint32_t>(audio_rate_));
        write_u32(audio_byte_rate);
        write_u16(4U);          // nBlockAlign
        write_u16(16U);         // wBitsPerSample

        const uint64_t strl1_end = static_cast<uint64_t>(file_.tellp());
        patch_u32(strl1_size_pos, static_cast<uint32_t>(strl1_end - strl1_start));
        patch_u32(hdrl_size_pos, static_cast<uint32_t>(strl1_end - hdrl_start));
        file_.seekp(static_cast<std::streamoff>(strl1_end), std::ios::beg);

        // LIST 'movi'
        movi_list_pos_ = static_cast<uint64_t>(file_.tellp());
        write_fourcc("LIST");
        write_u32(0U); // patched on stop()
        write_fourcc("movi");
    }

    bool transcode_with_ffmpeg() const {
        std::vector<std::string> args = {
            "ffmpeg", "-y", "-loglevel", "error", "-i", avi_path_
        };
        if (ext_lower_ == ".webm") {
            args.insert(args.end(), {"-c:v", "libvpx-vp9", "-crf", "30", "-b:v", "0", "-c:a", "libopus"});
        } else if (ext_lower_ == ".gif") {
            args.insert(args.end(), {"-vf", "fps=30,scale=752:-1:flags=lanczos"});
        } else {
            // .mp4 / .mkv / .mov
            args.insert(args.end(), {"-c:v", "libx264", "-preset", "fast", "-crf", "18",
                                     "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k"});
            if (ext_lower_ == ".mp4" || ext_lower_ == ".mov") {
                args.insert(args.end(), {"-movflags", "+faststart"});
            }
        }
        args.push_back(final_path_);

        std::vector<char *> argv;
        argv.reserve(args.size() + 1);
        for (auto &s : args) argv.push_back(const_cast<char *>(s.c_str()));
        argv.push_back(nullptr);

#ifdef _WIN32
        intptr_t rc = _spawnvp(_P_WAIT, "ffmpeg", argv.data());
        return (rc == 0);
#else
        pid_t pid = fork();
        if (pid < 0) return false;
        if (pid == 0) {
            execvp("ffmpeg", argv.data());
            _exit(127);
        }
        int status = 0;
        if (waitpid(pid, &status, 0) < 0) return false;
        return WIFEXITED(status) && (WEXITSTATUS(status) == 0);
#endif
    }

    bool                 active_             = false;
    bool                 need_ffmpeg_        = false;
    bool                 limit_reached_      = false;
    std::string          final_path_;
    std::string          avi_path_;
    std::string          ext_lower_;
    std::ofstream        file_;
    int                  width_              = 0;
    int                  height_             = 0;
    int                  audio_rate_         = 48000;
    uint32_t             frame_bytes_        = 0;
    uint32_t             video_frames_       = 0;
    uint32_t             total_audio_frames_ = 0;

    uint64_t             avih_total_frames_pos_ = 0;
    uint64_t             strh0_length_pos_      = 0;
    uint64_t             strh1_length_pos_      = 0;
    uint64_t             movi_list_pos_         = 0;

    uint64_t             audio_phase_ = 0;
    int64_t              audio_sum_l_ = 0;
    int64_t              audio_sum_r_ = 0;
    int64_t              audio_sum_n_ = 0;

    std::vector<uint8_t>  bgr_buf_;
    std::vector<int16_t>  audio_pending_;
    std::vector<IdxEntry> idx_;
};

} // namespace mindset_rec
