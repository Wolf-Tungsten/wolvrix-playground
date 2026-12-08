#pragma once
#include "fixture.hpp"

// Start each fetch stream at one of a small set of colliding virtual PCs.
// Reuse FTQ metadata returned by the RTL for updates to the same block.
class Directed {
    struct Block {
        Frame meta{};
        uint64_t pc{};
        unsigned position{};
        bool saved{};
    };
    std::array<Block,64> ftq_{};
    std::array<uint64_t,128> blockPc_{};
    unsigned tail_{};
    unsigned backpressure_{}, readyWithValidLow_{}, override2_{}, override3_{}, testReadbacks_{};
    unsigned redirectBoth_{}, stackWraps_{}, historyWraps_{}, injectedJumps_{};
    unsigned previousStackFlag_{}, previousHistoryFlag_{};
    static constexpr unsigned startTests = 550, testCycles = 12;
    static constexpr unsigned probeStart = startTests + (194+16)*testCycles;
    static constexpr unsigned afterTests = probeStart+40;
    static constexpr uint64_t jumpPc = 0x40100000, jumpTarget = 0x40113579;
    static void put(Frame& f, fixture::Pin p, uint64_t value) {
        set(f,p.bit,p.width,value);
    }
    static void word(Frame& f, fixture::Pin p, uint64_t pattern) {
        for (unsigned i=0; i<p.width; i+=64)
            set(f,p.bit+i,std::min(64u,p.width-i),pattern);
    }

    void testMemory(Frame& f, unsigned cycle) {
        namespace t = fixture::test;
        const unsigned bank = (cycle-startTests)/testCycles;
        const unsigned phase = (cycle-startTests)%testCycles;
        const bool write = phase == 1 || phase == 4, read = phase >= 7;
        const uint64_t pattern = phase == 1 ? UINT64_C(0xb6c54a97d2839e2f) : UINT64_C(0x493af6582d7c61d0);
        const uint64_t mask = phase == 1 ? UINT64_MAX : UINT64_C(0x5555555555555555);
        const unsigned address = 3+(bank%11);
        if (bank < 194) {
            const unsigned g = bank < 186 ? 0 : (bank-184)/2;
            put(f,t::array[g],36+bank);
            put(f,t::req[g],1);
            put(f,t::readen[g],read);
            put(f,t::writeen[g],write);
            put(f,t::addr[g],address);
            put(f,t::addr_rd[g],address);
            word(f,t::be[g],mask);
            word(f,t::indata[g],pattern);
        } else {
            const unsigned g = 5+bank-194;
            put(f,t::ack[g],1);
            put(f,t::re[g],read);
            put(f,t::we[g],write);
            put(f,t::selectedOH[g],1);
            put(f,t::addr_rd[g],address);
            word(f,t::wmask[g],mask);
            word(f,t::wdata[g],pattern);
        }
    }

    // Install one direct jump in MainBtb's align-0, bank-0, way-0 SRAM
    // through test port 52. A later ordinary fetch must predict its target.
    void injectJump(Frame& f, unsigned phase) {
        namespace t = fixture::test;
        f = {};
        set(f,port::io_ctrl_ubtbEnable,7,127);
        put(f,fixture::toFtq_prediction_ready,1);
        if (phase < 6) {
            put(f,t::array[0],52);
            put(f,t::req[0],1);
            put(f,t::writeen[0],1);
            put(f,t::addr[0],(jumpPc>>7)&255);
            put(f,t::addr_rd[0],(jumpPc>>7)&255);
            word(f,t::be[0],UINT64_MAX);
            const uint64_t entry = (((jumpPc>>15)&65535)<<30) | (2u<<28) | (4u<<22) | (jumpTarget&0xfffff);
            word(f,t::indata[0],entry);
        }
        put(f,fixture::fromFtq_redirect_valid,phase==9);
        put(f,fixture::redirect::target_addr,jumpPc);
        if (phase==20 || phase==30) {
            // Recover one slot before the end of the speculative RAS and
            // replay a call. The pushed return address crosses the wrap bit.
            put(f,fixture::fromFtq_redirect_valid,1);
            put(f,fixture::redirect::cfiPc_addr,jumpPc+6);
            put(f,fixture::redirect::attribute_rasAction,2);
            put(f,fixture::redirect::meta_ras_tosw_value,31);
            put(f,fixture::redirect::meta_ras_tosw_flag,phase==30);
            put(f,fixture::redirect::meta_ras_tosr_value,30);
            put(f,fixture::redirect::meta_ras_tosr_flag,phase==30);
        }
    }

public:
    template<class Ref> void observe(const Ref& ref, const Frame& frame, unsigned cycle) {
        backpressure_ += !ref.io_fromFtq_train_ready;
        readyWithValidLow_ += !ref.io_fromFtq_train_ready && !field(frame,port::io_fromFtq_train_valid,1);
        override2_ += ref.io_toFtq_prediction_bits_s2Override;
        override3_ += ref.io_toFtq_prediction_bits_s3Override;
        testReadbacks_ += lane(ref.boreChildrenBd_bore_outdata,0) != 0;
        redirectBoth_ += field(frame,port::io_fromFtq_redirect_valid,1) && ref.io_toFtq_prediction_bits_s2Override &&
                         ref.io_toFtq_prediction_bits_s3Override;
        if (cycle>=probeStart && cycle<afterTests && ref.io_toFtq_meta_valid)
            injectedJumps_ += ref.io_toFtq_perfMeta_s2Prediction_taken && ref.io_toFtq_perfMeta_s2Prediction_target_addr==jumpTarget;
        if (ref.io_toFtq_meta_valid) {
            const unsigned flag = ref.io_toFtq_meta_bits_redirectMeta_ras_tosw_flag;
            stackWraps_ += flag != previousStackFlag_;
            previousStackFlag_ = flag;
            const unsigned hist = ref.io_toFtq_meta_bits_redirectMeta_phr_phrPtr_flag;
            historyWraps_ += hist != previousHistoryFlag_;
            previousHistoryFlag_ = hist;
        }
        if (ref.io_toFtq_meta_valid) {
            auto& b = ftq_[tail_++ % ftq_.size()];
            b.meta = {};
            save_prediction_meta(b.meta,ref);
            b.pc = blockPc_[ref.io_toFtq_s3FtqPtr_flag*64 + ref.io_toFtq_s3FtqPtr_value];
            b.position = ref.io_toFtq_perfMeta_s3Prediction_cfiPosition;
            b.saved = true;
        }
        if (ref.io_toFtq_prediction_valid && field(frame,port::io_toFtq_prediction_ready,1) &&
            !ref.io_toFtq_prediction_bits_s2Override && !ref.io_toFtq_prediction_bits_s3Override) {
            const unsigned ptr = 64*field(frame,port::io_fromFtq_bpuPtr_flag,1) + field(frame,port::io_fromFtq_bpuPtr_value,6);
            blockPc_[ptr] = ref.io_toFtq_prediction_bits_startPc_addr;
        }
    }
    void drive(Frame& f, unsigned c) {
        using namespace fixture;
        if (c>=probeStart && c<afterTests) {
            injectJump(f,c-probeStart);
            return;
        }
        const unsigned phase = c >= afterTests ? c-afterTests : 0;
        bool trainBlock = c>=afterTests && (phase%4 != 0);
        const auto& b = ftq_[(tail_ - 1 - (phase%11)) % ftq_.size()];
        f = trainBlock && b.saved ? b.meta : Frame{};
        constexpr uint64_t base = 0x40000000;
        const unsigned tag = (phase/9)%40;
        const bool feedback = trainBlock && b.saved && phase%11<4;
        const auto pc = feedback ? b.pc : base + (tag<<11);
        const unsigned way = (phase/4)%4;
        const unsigned pos = feedback ? b.position : 2 + 2*way;
        const unsigned kind = phase%11<7 ? 1 : 3;
        const unsigned action = kind == 1 ? 0 : (phase/128)%2 ? 1 : 2;
        set(f,port::io_ctrl_ubtbEnable,7,127);
        set(f,port::reset,1,c<5 || (c>afterTests && phase%32768 == 32767));
        put(f,resetVector_addr,base);
        put(f,toFtq_prediction_ready,phase%17<12);
        const bool redir = c>=afterTests && phase%9 == 0;
        put(f,fromFtq_redirect_valid,redir);
        put(f,redirect::cfiPc_addr,pc+pos);
        put(f,redirect::target_addr,pc);
        put(f,redirect::taken,1);
        put(f,redirect::attribute_branchType,kind);
        put(f,redirect::attribute_rasAction,action);
        put(f,fromFtq_bpuPtr_value,phase);
        put(f,fromFtq_bpuPtr_flag,phase>>6);
        put(f,fromFtq_commit_valid,c>=afterTests && phase%3 == 0);
        put(f,commit::meta_attribute_rasAction,action);
        put(f,fromFtq_train_valid,trainBlock);
        for (auto& group : train::startPcVec_dup_addr)
            for (unsigned i=0; i<2; ++i) put(f,group[i],pc+16*i);
        put(f,train::branches_valid[0],1);
        put(f,train::branches_bits_taken[0],(phase/7)%3 != 0);
        put(f,train::branches_bits_mispredict[0],1);
        put(f,train::branches_bits_cfiPosition[0],pos);
        put(f,train::branches_bits_target_addr[0],phase%5 ? pc : base);
        put(f,train::branches_bits_attribute_branchType[0],kind);
        put(f,train::branches_bits_attribute_rasAction[0],action);
        if (phase%5 == 0) {
            // Request a TAGE + SC bank read even on cycles with train.valid low.
            put(f,train::meta_mbtb_entries_rawHit[0][way],1);
            put(f,train::meta_mbtb_entries_position[0][way],pos);
            put(f,train::meta_sc_tagePredValid[way],1);
            put(f,train::meta_sc_useScPred[way],0);
        }
        if (c>=startTests && c<probeStart) testMemory(f,c);
    }
    void report(unsigned cycles) const {
        std::printf("DIRECTED train_stall=%u stall_valid_low=%u s2_overrides=%u s3_overrides=%u mbist_nonzero=%u "
                    "mbist_jump=%u redirect_both=%u stack_flag_changes=%u history_flag_changes=%u\n",
                    backpressure_,readyWithValidLow_,override2_,override3_,testReadbacks_,injectedJumps_,redirectBoth_,
                    stackWraps_,historyWraps_);
        if (cycles>=afterTests+10000 && (!readyWithValidLow_ || !override2_ || !override3_ || !testReadbacks_ || !injectedJumps_))
            throw std::runtime_error("directed replay missed an expected coverage point");
    }
};
