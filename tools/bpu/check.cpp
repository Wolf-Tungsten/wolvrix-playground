#include "VReference.h"
#ifdef XS_BPU_CHECK_GRHSIM
#include "grhsim_Bpu.hpp"
struct VCandidate : GrhSIM_Bpu {
    VCandidate(VerilatedContext*, const char*) { init(); }
};
#elif defined(XS_BPU_CHECK_DIRECT)
#include "standalone.hpp"
struct VCandidate {
    xs_bpu::cmodel::Standalone model;
    xs_bpu::cmodel::Inputs in;
    VCandidate(VerilatedContext*, const char*) {}
    void eval() { model.eval(in); }
};
#else
#include "VCandidate.h"
#endif
#include <array>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <random>
#include <stdexcept>
#include <string>

template<class Wide> uint32_t lane(const Wide& x, unsigned i) { return x[i]; }
template<class Wide> void set_lane(Wide& x, unsigned i, uint32_t v) { x[i] = v; }
// Verilator stores packed ports as 32-bit limbs and native GrhSIM uses 64.
template<std::size_t N> uint32_t lane(const std::array<uint64_t,N>& x, unsigned i) {
    return uint32_t(x[i/2] >> (32*(i%2)));
}
template<std::size_t N> void set_lane(std::array<uint64_t,N>& x, unsigned i, uint32_t v) {
    unsigned shift = 32*(i%2);
    x[i/2] = (x[i/2] & ~(uint64_t(UINT32_MAX) << shift)) | (uint64_t(v) << shift);
}

using Frame = std::array<uint64_t, (6011 + 63) / 64>;
#ifdef XS_BPU_CHECK_DIRECT
static void drive(VCandidate& c, const Frame& f) { c.in.words = f; }
#endif
static uint64_t mask(unsigned width) { return width == 64 ? ~uint64_t(0) : (uint64_t(1) << width) - 1; }
static uint64_t field(const Frame& f, unsigned b, unsigned w) {
    unsigned pos = b % 64;
    uint64_t value = f[b / 64] >> pos;
    if (w > 64 - pos) value |= f[b / 64 + 1] << (64 - pos);
    return value & mask(w);
}
static void set(Frame& f, unsigned b, unsigned w, uint64_t v) {
    const unsigned pos = b % 64;
    const uint64_t bits = mask(w);
    f[b / 64] = (f[b / 64] & ~(bits << pos)) | ((v & bits) << pos);
    if (w > 64 - pos)
        f[b / 64 + 1] = (f[b / 64 + 1] & ~(bits >> (64-pos))) | ((v & bits) >> (64-pos));
}
[[noreturn]] static void mismatch(unsigned cycle,const char* phase,const char* port,uint64_t ref,uint64_t got) {
    std::fprintf(stderr,"cycle=%u phase=%s port=%s RTL=0x%llx C++=0x%llx\n",cycle,phase,port,
                 (unsigned long long)ref,(unsigned long long)got);
    std::exit(1);
}
#include "io.hpp"
#include "directed.hpp"

int main(int argc,char** argv) {
    const unsigned cycles = argc>1 ? std::stoul(argv[1]) : 20000;
    const unsigned seed = argc>2 ? std::stoul(argv[2]) : 1;
    std::mt19937_64 rng(seed);
    VerilatedContext ctx;
    ctx.threads(1);
    ctx.randReset(0);
    VReference ref(&ctx,"reference");
    VCandidate dut(&ctx,"candidate");
    Frame f{};
    std::chrono::steady_clock::duration reference_eval{}, candidate_eval{};
    std::ifstream replay;
    const bool runtimeReplay = argc > 3 && std::string(argv[3]) == "--runtime";
    const bool directed = argc > 3 && std::string(argv[3]) == "--directed";
    Directed scenario;
    if (argc > 3 && !directed) {
        replay.open(runtimeReplay ? argv[4] : argv[3], std::ios::binary);
        if (!replay) throw std::runtime_error("cannot open BPU input trace");
    }
    auto eval = [&](unsigned cycle,const char* phase) {
        drive(ref,f);
        drive(dut,f);
        if (std::getenv("XS_BPU_CHECK_TIMING")) {
            auto begin = std::chrono::steady_clock::now();
            ref.eval();
            reference_eval += std::chrono::steady_clock::now() - begin;
            begin = std::chrono::steady_clock::now();
            dut.eval();
            candidate_eval += std::chrono::steady_clock::now() - begin;
        } else {
            ref.eval();
            dut.eval();
        }
        compare(ref,dut,cycle,phase);
    };
    eval(0,"power-on");
    for (unsigned c=0; c<cycles; ++c) {
        if (runtimeReplay) {
            uint32_t event[2];
            if (!replay.read(reinterpret_cast<char*>(event), sizeof(event)))
                throw std::runtime_error("incomplete BPU runtime trace header");
            if (!replay.read(reinterpret_cast<char*>(f.data()), sizeof(f)))
                throw std::runtime_error("incomplete BPU runtime trace frame");
            if (event[0] && event[1]) {
                if (!field(f, port::clock, 1))
                    throw std::runtime_error("rising BPU event captured with clock low");
                set(f, port::clock, 1, 0);
                eval(c, "runtime-pre-edge");
                set(f, port::clock, 1, 1);
            }
            eval(c, event[0] ? (event[1] ? "runtime-rising" : "runtime-step") : "runtime-latch");
            continue;
        } else if (replay.is_open()) {
            if (!replay.read(reinterpret_cast<char*>(f.data()),sizeof(f)))
                throw std::runtime_error("incomplete BPU input trace");
        } else if (directed) {
            scenario.drive(f,c);
        } else {
            if (c>530 && c%4 != 0) {
                // Change all payload bits even when the corresponding valid is low.
                for (unsigned i=0;i<(port::boreChildrenBd_bore_array+63)/64;++i) f[i]=rng();
            }
            set(f,port::io_resetVector_addr,47,0x80000000);
            set(f,port::io_ctrl_ubtbEnable,7,(c/509)%3 ? 127 : rng());
            set(f,port::io_toFtq_prediction_ready,1,c%13>2);
            set(f,port::io_fromFtq_train_valid,1,c>530 && (c%7<3));
            set(f,port::io_fromFtq_commit_valid,1,c>530 && (c%6==0));
            set(f,port::io_fromFtq_redirect_valid,1,c>530 && c%43==0);
            set(f,port::io_fromFtq_redirect_bits_target_addr,50,0x80000000+32*(rng()%8));
            set(f,port::reset,1,c<5 || c%5051==5049);
            if (c>2000 && c%257<8) {
                // Drive the emitted SRAM test bus, including write masks/readback.
                for (unsigned i=port::boreChildrenBd_bore_array/64+1;i<f.size();++i) f[i]=rng();
            } else {
                for (unsigned i=port::boreChildrenBd_bore_array/64+1;i<f.size();++i) f[i]=0;
            }
        }
        set(f,port::clock,1,0);
        eval(c,"settle-low");
        if (!replay.is_open() && c%17==0) {
            set(f,port::io_toFtq_prediction_ready,1,!field(f,port::io_toFtq_prediction_ready,1));
            eval(c,"backpressure");
        }
        if (directed) scenario.observe(ref,f,c);
        set(f,port::clock,1,1);
        eval(c,"rising");
        if (directed && c%19 == 0) {
            // Change the live read-bank arbitration while the SRAM clock gates
            // are closed. The next active edge still samples the later low phase.
            const Frame held = f;
            set(f,port::io_fromFtq_redirect_valid,1,1);
            set(f,port::io_fromFtq_redirect_bits_target_addr,50,c*31u);
            set(f,port::io_fromFtq_train_valid,1,0);
            set(f,port::io_fromFtq_train_bits_meta_phr_phrPtr_value,10,c%532);
            eval(c,"high-combinational");
            f = held;
            eval(c,"high-restored");
        }
        if (!replay.is_open() && (directed ? c%32768==16000 : c%5051==3000)) {
            set(f,port::reset,1,1);
            eval(c,"async-reset-high");
        }
        set(f,port::clock,1,0);
        eval(c,"falling");
    }
    if (directed) scenario.report(cycles);
    std::printf("PASS cycles=%u seed=%u outputs=473 bits=3043\n",cycles,seed);
    if (std::getenv("XS_BPU_CHECK_TIMING")) {
        const double reference_seconds = std::chrono::duration<double>(reference_eval).count();
        const double candidate_seconds = std::chrono::duration<double>(candidate_eval).count();
        std::printf("TIMING rtl_eval_s=%.6f cpp_eval_s=%.6f rtl_cycles_per_second=%.0f "
                    "cpp_cycles_per_second=%.0f rtl_over_cpp=%.3f\n",
                    reference_seconds, candidate_seconds,
                    reference_seconds ? cycles / reference_seconds : 0,
                    candidate_seconds ? cycles / candidate_seconds : 0,
                    candidate_seconds ? reference_seconds / candidate_seconds : 0);
    }
}
