#include "standalone.hpp"

namespace xs_bpu::cmodel {

// Counterpart of the combinational train.ready and transparent clock gates
// in ready.sv for a caller running C++ directly, without an HDL scheduler.
bool Bpu::sampleInputs(const Inputs& in, LowPhase* low) const {
    namespace i = pins::input;
    namespace l = pins::low;
    const auto r = request(in.get(i::toFtq_prediction_ready), in.get(i::fromFtq_redirect_valid) ? &in : nullptr);
    const auto tr = training(in,true);
    const bool needTage = ctrl_.tage && tr.tage.readTables;
    const bool needSc = ctrl_.sc && tr.sc.needsRead;
    bool collide = needSc && ((tr.micro.pc ^ r.pc) & 1) == 0;
    unsigned predBanks = 0, trainBanks = 0;
    const auto h = path_.lookup(r.path);
    if (ctrl_.tage && r.fire.s0) {
        const auto prediction = tageIndex(r.pc,h.next);
        for (unsigned t=0; t<Tage::tables; ++t) {
            const auto b = tr.tage.lookup[t].bank;
            predBanks |= prediction[t].bank << (2*t);
            trainBanks |= b << (2*t);
            collide |= needTage && prediction[t].bank == b;
        }
    } else if (needTage && low) {
        for (unsigned t=0; t<Tage::tables; ++t) trainBanks |= tr.tage.lookup[t].bank << (2*t);
    }
    const bool ready = !r.fire.s0 || !collide;
    if (!low) return ready;
    *low = {};
    const bool train = ready && in.get(i::fromFtq_train_valid);
    low->add(l::fire0,r.fire.s0);
    low->add(l::fire1,r.fire.s1);
    low->add(l::pc,r.pc);
    low->add(l::oldFold,h.previous[2]);
    low->add(l::predBanks,predBanks);
    low->add(l::trainBanks,trainBanks);
    low->add(l::tageTrain,train && needTage);
    low->add(l::scTrain,train && needSc);
    low->add(l::scTrainBank,in.get(i::train::startPcVec_dup_addr[1][0]));
    low->add(l::commonValid,common_.lookup(r.common).history.valid);
    low->add(l::trainHistory,in.get(i::train::meta_commonHR_valid));
    for (unsigned n=0;n<210;++n)
        if (in.get(i::sram::cgen[n])) low->add({l::cgen.bit+n,1},1);
    for (unsigned n=0;n<16;++n) {
        const auto g=n+5;
        low->add({l::scAck.bit+n,1},in.get(i::test::ack[g]));
        low->add({l::scTest.bit+n,1},in.get(i::test::re[g]) || in.get(i::test::we[g]));
    }
    return ready;
}

Standalone::Standalone() {
    copyOutputs();
    outputs_.words[0] |= 1;
}
void Standalone::copyOutputs() {
    // The first public output, train.ready, is live. The DPI publication starts
    // at the next public bit and encodes two nonzero power-on constants.
    Outputs bias{};
    bias.add(pins::output::toFtq_prediction_bits_endPosition,31);
    bias.add(pins::output::perf::bpSource_s3Source,5);
    std::uint64_t carry = 0;
    for (unsigned i=0;i<outputs_.words.size();++i) {
        auto value = published_.words[i] ^ bias.words[i];
        outputs_.words[i] = (value<<1) | carry;
        carry = value>>63;
    }
    outputs_.words.back() &= (std::uint64_t{1} << (3043%64))-1;
}
void Standalone::eval(const Inputs& in) {
    const bool clock=in.get(pins::input::clock), reset=in.get(pins::input::reset);
    const bool rising=clock && !clock_, edge=rising || (reset && !reset_);
    bool ready=bpu_.sampleInputs(in,clock ? nullptr : &low_);
    if (edge) {
        published_={};
        bpu_.step(rising,reset,ready && in.get(pins::input::fromFtq_train_valid),in,low_,published_);
        copyOutputs();
        ready=bpu_.sampleInputs(in,clock ? nullptr : &low_);
    }
    outputs_.words[0] = (outputs_.words[0] & ~std::uint64_t{1}) | ready;
    clock_=clock;
    reset_=reset;
}
} // namespace xs_bpu::cmodel
