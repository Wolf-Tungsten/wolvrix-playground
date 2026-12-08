#pragma once

#include "ahead_btb.hpp"
#include "common_history.hpp"
#include "ittage.hpp"
#include "main_btb.hpp"
#include "micro_btb.hpp"
#include "micro_tage.hpp"
#include "path_history.hpp"
#include "pins.hpp"
#include "ras.hpp"
#include "statistical_corrector.hpp"
#include "tage.hpp"

namespace xs_bpu::cmodel {

using Inputs = Packed<pins::inputBits>;
using Outputs = Packed<pins::outputBits>;
using LowPhase = Packed<pins::lowBits>;

// Bpu.scala, single-core DefaultConfig. The FTQ observes three guesses for
// the same fetch block. An older stage can replace an earlier guess even when
// the FTQ has stopped accepting new S1 predictions.
class Bpu {
public:
    Bpu();
    void step(bool rising, bool reset, bool trainFire, const Inputs& input,
              const LowPhase& gates, Outputs& output);

private:
    friend class Standalone;
    bool sampleInputs(const Inputs& input, LowPhase* low) const;
    using Ways = std::array<MainBtb::Result, 10>;
    using Positions = std::array<unsigned, 10>;
    struct Control {
        bool micro{}, ahead{}, main{}, tage{}, sc{}, indirect{}, ras{};
        static Control sample(const Inputs& in);
    };
    struct EarlyMeta {
        AheadBtb::State ahead;
        MicroTage::Training microTage;
        PathHistory::Checkpoint history;
        PathHistory::Folds folds{};
        bool aheadValid{};
    };
    struct FetchPayload {
        Pc pc{};
        Prediction early, sequential;
        EarlyMeta meta;
        unsigned earlySource{}, ftqPtr{};
    };
    struct Stage2 : FetchPayload { Positions order{}; };
    struct Stage3 : FetchPayload {
        Prediction middle;
        Ways ways{};
        std::array<Tage::Result, 10> tage{};
        unsigned middleSource{}, useProvider{}, useSc{};
        int takenWay = -1;
        std::array<bool,2> victimTaken{};
        int middleWay = -1;
        bool middleOverride{};
    };
    struct Choice {
        Prediction branch;
        unsigned source{};
        int way = -1;
        bool override{};
    };
    struct Predictions {
        Choice early, middle, late;
        Ways ways{};
        std::array<StatisticalCorrector::Meta,10> scMeta{};
        unsigned slowMask{}, condHits{}, useProvider{}, useSc{};
    };
    struct Request {
        Pc pc{};
        PipelineFire fire;
        bool redirect{}, stall{};
        PathHistory::Request path;
        CommonHistory::Input common;
    };
    struct Training {
        MainBtb::Training main;
        MicroBtb::Training micro;
        Tage::Training tage;
        StatisticalCorrector::Training sc;
        IndirectTage::Training indirect;
    };
    struct Access {
        AheadBtb::Input ahead;
        MicroTage::Input microTage;
        MainBtb::Input main;
        IndirectTage::Input indirect;
        Tage::TestPorts tageTest{};
        Tage::Low tageLow{};
        StatisticalCorrector::TestPorts scTest{};
        std::uint32_t scClocks{};
    };
    Control ctrl_, delayed_;
    Pc startPc_{}, s1Pc_{};
    Stage2 s2_;
    Stage3 s3_;
    bool valid1_{}, valid2_{}, valid3_{}, ready_{}, reset1_{}, reset2_{};
    MicroBtb microBtb_;
    AheadBtb ahead_;
    MicroTage microTage_;
    MainBtb main_;
    Tage tage_;
    unsigned allocationPhase_{};
    StatisticalCorrector sc_;
    IndirectTage indirect_;
    ReturnStack ras_;
    MicroRas microRas_;
    PathHistory path_;
    CommonHistory common_;
    Mbist mbist_;
    Predictions predictions_;

    static int firstTaken(unsigned mask, const Positions& order);
    Predictions predict() const;
    Choice earlyPrediction() const;
    Choice latePrediction() const;
    Request request(bool ftqReady, const Inputs* redirect) const;
    EarlyMeta earlyMeta() const;
    Training training(const Inputs& in, bool fire) const;
    void sramAccess(Access& a, const Inputs& in, const LowPhase& gates) const;
    void routeTestPorts(Access& a, const Inputs& in, const LowPhase& gates) const;
    void sampleMbist(bool reset, const Inputs& in);
    void publish(Outputs& out) const;
    void publishSram(Outputs& out) const;
    void latch(bool rising, bool reset, bool initialized, const Request& req, const Inputs& in,
               const Positions& positions, const EarlyMeta& meta, const std::array<Tage::Result,10>& tage);
    static Tage::Lookup tageIndex(Pc pc, const PathHistory::Folds& h);
    static IndirectTage::Folds indirectFolds(const PathHistory::Folds& h);
    static MicroTage::Folds microFolds(const PathHistory::Folds& h) { return {h[1],h[2],h[5],h[6]}; }
};

} // namespace xs_bpu::cmodel
