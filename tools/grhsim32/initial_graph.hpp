#pragma once
#include "fine_guard_classification.hpp"
#include "static_sparsity_prior.hpp"
#include <algorithm>
#include <charconv>
#include <climits>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <deque>
#include <map>
#include <numeric>
#include <span>
#include <unordered_map>
#include "state_cut.hpp"

struct InitialGraphOptions {
    uint32_t stateEdgeScale = 0;
    bool fullPrimitiveWork = false;
    bool staticSparsityPrior = false;
    std::string holdsFilename = "writer_holds.csv";
    std::filesystem::path outputHgrPath{};
    bool emitReducedGraph = true;
    uint32_t partitions = 32;
    uint64_t epsilonNum = 5;
    uint64_t epsilonDen = 100;
};

namespace detail_isolate
{

inline std::vector<uint32_t> selectOversizedNodes(const std::vector<std::array<uint64_t, 6>> &weights,
                                                  uint32_t partitions,
                                                  uint64_t epsNum,
                                                  uint64_t epsDen)
{
    if (partitions <= 1 || partitions > weights.size() || epsDen == 0)
    {
        throw std::runtime_error("invalid partition count or imbalance for oversized isolation");
    }
    std::vector<uint8_t> removed(weights.size(), 0u);
    std::vector<uint32_t> isolated;
    std::array<uint64_t, 6> totals{};
    for (const auto &row : weights)
    {
        for (std::size_t d = 0; d < 6; ++d) totals[d] += row[d];
    }

    while (partitions - isolated.size() > 1)
    {
        const uint64_t lanes = partitions - isolated.size();
        // capacity[d] = ceil(totals[d] / lanes) * (epsDen + epsNum) / epsDen
        // score(node, d) = weights[node][d] * epsDen / capNum[d]
        std::array<unsigned __int128, 6> capNum{};
        for (std::size_t d = 0; d < 6; ++d)
        {
            const unsigned __int128 ceilAvg = (static_cast<unsigned __int128>(totals[d]) + lanes - 1u) / lanes;
            capNum[d] = ceilAvg * static_cast<unsigned __int128>(epsDen + epsNum);
        }

        auto bestAxisRatio = [&](std::size_t node) -> std::pair<unsigned __int128, unsigned __int128>
        {
            unsigned __int128 bestNum = 0;
            unsigned __int128 bestDen = 1;
            for (std::size_t d = 0; d < 6; ++d)
            {
                if (capNum[d] == 0) continue;
                const unsigned __int128 curNum = static_cast<unsigned __int128>(weights[node][d]) * epsDen;
                const unsigned __int128 curDen = capNum[d];
                if (curNum * bestDen > bestNum * curDen)
                {
                    bestNum = curNum;
                    bestDen = curDen;
                }
            }
            return {bestNum, bestDen};
        };

        std::size_t largest = SIZE_MAX;
        unsigned __int128 bestNum = 0;
        unsigned __int128 bestDen = 1;
        for (std::size_t node = 0; node < weights.size(); ++node)
        {
            if (removed[node]) continue;
            const auto [curNum, curDen] = bestAxisRatio(node);
            if (largest == SIZE_MAX || curNum * bestDen > bestNum * curDen)
            {
                largest = node;
                bestNum = curNum;
                bestDen = curDen;
            }
        }
        // Stop when score(largest) <= 1  <=>  bestNum <= bestDen
        if (largest == SIZE_MAX || bestNum <= bestDen)
        {
            break;
        }
        isolated.push_back(static_cast<uint32_t>(largest));
        removed[largest] = 1u;
        for (std::size_t d = 0; d < 6; ++d)
        {
            totals[d] -= weights[largest][d];
        }
    }
    return isolated;
}

} // namespace detail_isolate

// Six independent static load dimensions. No traces, old labels or timing fit.
inline std::vector<std::array<uint64_t, 6>>
computeInitialGraphNodeWeights(const Extractor &extract, const arrival_context::Model &backend,
                               const std::filesystem::path &folder,
                               const InitialGraphOptions &opts)
{
    using Load = std::array<uint64_t, 6>;
    const auto classes = fine_guard::read(backend, folder, opts.holdsFilename);
    std::vector<Load> demandWork(backend.demands.size()), weights(extract.model.atomCount);
    for (const auto &item : backend.items)
    {
        const bool isCompute = backend.compute.at(item.context);
        if (!opts.fullPrimitiveWork && !isCompute) continue;
        const uint64_t rawWork = opts.fullPrimitiveWork
            ? (isCompute ? (item.work[0] + item.work[1] + item.work[2])
                         : (item.work[3] + item.work[4] + item.work[5]))
            : item.work[0];
        if (rawWork == 0) continue;

        uint64_t mask = 0, unguarded = 0;
        if (item.sources != 0 && item.sources < backend.sources.size() && !backend.sources.at(item.sources).empty())
        {
            for (const auto rootId : backend.sources.at(item.sources))
            {
                const auto &root = backend.roots.at(rootId);
                auto m = root.mask, u = classes.at(rootId).unguardedClock;
                if (root.kind == 1 && root.owner != arrival_context::noOwner)
                {
                    m |= arrival_context::nextHalf(m);
                    u |= arrival_context::nextHalf(u);
                }
                mask |= m;
                unguarded |= u;
            }
        }
        else
        {
            mask = item.mask;
            unguarded = item.commitUnguarded;
        }

        auto &work = demandWork.at(item.demand);
        if (!opts.staticSparsityPrior)
        {
            for (unsigned phase = 0; phase < 2; ++phase)
                if (mask & (uint64_t{1} << phase))
                    work[phase + ((unguarded & (uint64_t{1} << phase)) ? 0 : 2)] += rawWork;
            if (mask & arrival_context::unknown) work[4] += rawWork;
            work[5] += rawWork;
        }
        else
        {
            const double p = std::clamp(item.prior, static_sparsity::kMinWakeupPrior, 1.0);
            const uint64_t scaledFull = static_sparsity::kFixedPointScale * rawWork;
            const uint64_t scaledExp = std::max<uint64_t>(
                1, static_cast<uint64_t>(std::llround(static_cast<double>(scaledFull) * p)));
            for (unsigned phase = 0; phase < 2; ++phase)
            {
                if (mask & (uint64_t{1} << phase))
                {
                    // Axis 0/1: Expected dynamic work in Phase 0 / Phase 1
                    work[phase] += scaledExp;
                    // Axis 2/3: High-activity core concentration guard (prevents stacking hot cones)
                    if (p >= 0.35 || (unguarded & (uint64_t{1} << phase)))
                        work[phase + 2] += scaledExp;
                }
            }
            if (mask & arrival_context::unknown) work[4] += scaledExp;
            // Axis 5: Un-discounted static total work cap (protects .text size & burst lower bound)
            work[5] += scaledFull;
        }
    }
    for (std::size_t d = 0; d < backend.demands.size(); ++d)
    {
        std::vector<uint32_t> atoms;
        for (const auto piece : backend.demands[d])
        {
            const auto &pins = extract.model.pieces.at(piece).atoms;
            atoms.insert(atoms.end(), pins.begin(), pins.end());
        }
        sortUnique(atoms);
        if (atoms.empty()) continue;
        for (std::size_t axis = 0; axis < 6; ++axis)
        {
            const auto quotient = demandWork[d][axis] / atoms.size();
            const auto remainder = demandWork[d][axis] % atoms.size();
            for (std::size_t i = 0; i < atoms.size(); ++i)
                weights[atoms[(d + i) % atoms.size()]][axis] += quotient + (i < remainder);
        }
    }
    return weights;
}

namespace detail_hgr_io
{

class BufferedFileWriter {
    FILE *fp_ = nullptr;
    std::vector<char> buf_;
    static constexpr std::size_t kCapacity = 4 * 1024 * 1024;

public:
    explicit BufferedFileWriter(const std::filesystem::path &path) {
        fp_ = std::fopen(path.c_str(), "wb");
        if (!fp_) throw std::runtime_error("failed to open output file: " + path.string());
        buf_.reserve(kCapacity);
    }
    ~BufferedFileWriter() {
        if (fp_) {
            flushNoThrow();
            std::fclose(fp_);
        }
    }
    BufferedFileWriter(const BufferedFileWriter &) = delete;
    BufferedFileWriter &operator=(const BufferedFileWriter &) = delete;

    void flushNoThrow() noexcept {
        if (fp_ && !buf_.empty()) {
            (void)std::fwrite(buf_.data(), 1, buf_.size(), fp_);
            buf_.clear();
        }
    }

    void flush() {
        if (!buf_.empty()) {
            if (std::fwrite(buf_.data(), 1, buf_.size(), fp_) != buf_.size())
                throw std::runtime_error("buffered write failed");
            buf_.clear();
        }
    }

    void ensure(std::size_t n) {
        if (buf_.size() + n > kCapacity) flush();
    }

    void putChar(char c) {
        ensure(1);
        buf_.push_back(c);
    }

    void putStr(std::string_view s) {
        if (s.size() > kCapacity) {
            flush();
            if (std::fwrite(s.data(), 1, s.size(), fp_) != s.size())
                throw std::runtime_error("buffered write failed");
            return;
        }
        ensure(s.size());
        buf_.insert(buf_.end(), s.begin(), s.end());
    }

    void putUint(uint64_t v) {
        ensure(24);
        const std::size_t old = buf_.size();
        buf_.resize(old + 24);
        auto [ptr, ec] = std::to_chars(buf_.data() + old, buf_.data() + old + 24, v);
        (void)ec;
        buf_.resize(static_cast<std::size_t>(ptr - buf_.data()));
    }

    void seekAndWrite(long offset, std::string_view data) {
        flush();
        if (std::fseek(fp_, offset, SEEK_SET) != 0)
            throw std::runtime_error("buffered seek failed");
        if (std::fwrite(data.data(), 1, data.size(), fp_) != data.size())
            throw std::runtime_error("buffered overwrite failed");
    }

    void close() {
        if (fp_) {
            flush();
            const int rc = std::fclose(fp_);
            fp_ = nullptr;
            if (rc != 0) throw std::runtime_error("buffered close failed");
        }
    }
};

struct DedupHyperedgeTable {
    struct Entry {
        std::span<const uint32_t> pins;
        uint64_t weight = 0;
    };
    struct SpanHash {
        std::size_t operator()(std::span<const uint32_t> s) const noexcept {
            uint64_t h = 14695981039346656037ULL ^ (static_cast<uint64_t>(s.size()) * 0x9e3779b97f4a7c15ULL);
            for (uint32_t v : s) {
                h ^= static_cast<uint64_t>(v) + 0x9e3779b97f4a7c15ULL + (h << 6) + (h >> 2);
            }
            return static_cast<std::size_t>(h);
        }
    };
    struct SpanEq {
        bool operator()(std::span<const uint32_t> a, std::span<const uint32_t> b) const noexcept {
            return a.size() == b.size() &&
                   (a.empty() || std::memcmp(a.data(), b.data(), a.size() * sizeof(uint32_t)) == 0);
        }
    };

    std::vector<Entry> edges;
    std::unordered_map<std::span<const uint32_t>, std::size_t, SpanHash, SpanEq> indexByPins;

    void reserve(std::size_t n) {
        edges.reserve(n);
        indexByPins.reserve(n);
    }

    std::size_t add(std::span<const uint32_t> sortedUniquePins, uint64_t weight) {
        if (sortedUniquePins.size() <= 1 || weight == 0) return SIZE_MAX;
        auto [it, inserted] = indexByPins.emplace(sortedUniquePins, edges.size());
        if (inserted) {
            edges.push_back({sortedUniquePins, weight});
            return edges.size() - 1;
        } else {
            edges[it->second].weight += weight;
            return it->second;
        }
    }

    static uint32_t clampWeight(uint64_t w) noexcept {
        return static_cast<uint32_t>(std::min<uint64_t>(std::max<uint64_t>(1ULL, w),
                                                        static_cast<uint64_t>(INT_MAX)));
    }
};

// Zero-copy normalized state-cut hyperedge builder: avoids cloning extract.model.values
// (which can exceed 3+ GiB on high-fanout cut-mem-read graphs) and deduplicates repeated
// (readerSet, writerAtom) pairs before materializing any merged pin vectors.
inline void addStateCutEdgesToDedup(const Extractor &extract,
                                    uint32_t stateEdgeScale,
                                    DedupHyperedgeTable &dedup,
                                    std::deque<std::vector<uint32_t>> &ownedPinStorage) {
    const auto &vals = extract.model.values;
    std::vector<uint32_t> valOrder(vals.size());
    std::iota(valOrder.begin(), valOrder.end(), 0u);
    std::sort(valOrder.begin(), valOrder.end(), [&](uint32_t a, uint32_t b) {
        return vals[a].key < vals[b].key;
    });

    std::unordered_map<std::span<const uint32_t>, uint32_t,
                       DedupHyperedgeTable::SpanHash, DedupHyperedgeTable::SpanEq> rsMap;
    rsMap.reserve(std::min<std::size_t>(vals.size(), 262144u));
    std::vector<std::span<const uint32_t>> rsSpans;
    std::vector<int64_t> rsDirectEdgeIdx;
    rsSpans.reserve(std::min<std::size_t>(vals.size(), 262144u));
    rsDirectEdgeIdx.reserve(std::min<std::size_t>(vals.size(), 262144u));

    std::unordered_map<uint64_t, std::size_t> extraPairToEdgeIdx;
    extraPairToEdgeIdx.reserve(vals.size() / 4u + 64u);

    for (std::size_t oi = 0; oi < valOrder.size(); ++oi) {
        const auto &value = vals[valOrder[oi]];
        if (oi > 0 && vals[valOrder[oi - 1]].key == value.key)
            throw std::runtime_error("duplicate repcut directed value key in initial graph");
        const uint32_t w = grhsim32::stateCutWeight(value.width, stateEdgeScale);
        std::span<const uint32_t> ra(value.readerAtoms.data(), value.readerAtoms.size());
        bool strictlySorted = true;
        for (std::size_t k = 1; k < ra.size(); ++k) {
            if (ra[k] <= ra[k - 1]) { strictlySorted = false; break; }
        }
        if (!strictlySorted) {
            ownedPinStorage.emplace_back(ra.begin(), ra.end());
            auto &tmp = ownedPinStorage.back();
            std::sort(tmp.begin(), tmp.end());
            tmp.erase(std::unique(tmp.begin(), tmp.end()), tmp.end());
            ra = std::span<const uint32_t>(tmp.data(), tmp.size());
        }
        if (value.writerAtom != wolvrix::lib::transform::kRepcutNoAtom) {
            if (ra.empty()) continue;
            uint32_t sid = 0;
            auto [it, inserted] = rsMap.emplace(ra, static_cast<uint32_t>(rsSpans.size()));
            if (inserted) {
                sid = static_cast<uint32_t>(rsSpans.size());
                rsSpans.push_back(ra);
                rsDirectEdgeIdx.push_back(-1);
            } else {
                sid = it->second;
            }
            if (std::binary_search(ra.begin(), ra.end(), value.writerAtom)) {
                if (ra.size() > 1) {
                    if (rsDirectEdgeIdx[sid] >= 0) {
                        dedup.edges[static_cast<std::size_t>(rsDirectEdgeIdx[sid])].weight += w;
                    } else {
                        rsDirectEdgeIdx[sid] = static_cast<int64_t>(dedup.add(rsSpans[sid], w));
                    }
                }
            } else {
                const uint64_t pairKey = (static_cast<uint64_t>(sid) << 32) | static_cast<uint64_t>(value.writerAtom);
                auto pit = extraPairToEdgeIdx.find(pairKey);
                if (pit != extraPairToEdgeIdx.end()) {
                    dedup.edges[pit->second].weight += static_cast<uint64_t>(w);
                } else {
                    std::vector<uint32_t> pins;
                    pins.reserve(ra.size() + 1);
                    const auto pos = std::lower_bound(ra.begin(), ra.end(), value.writerAtom);
                    pins.insert(pins.end(), ra.begin(), pos);
                    pins.push_back(value.writerAtom);
                    pins.insert(pins.end(), pos, ra.end());
                    ownedPinStorage.push_back(std::move(pins));
                    const std::size_t edgeIdx = dedup.add(ownedPinStorage.back(), static_cast<uint64_t>(w));
                    if (edgeIdx != SIZE_MAX) extraPairToEdgeIdx.emplace(pairKey, edgeIdx);
                }
            }
        } else if (stateEdgeScale && !ra.empty()) {
            std::vector<uint32_t> pins(ra.begin(), ra.end());
            for (const auto &user : extract.model.inferredOwners.at(value.inferredOwner).userAtoms)
                pins.insert(pins.end(), user.begin(), user.end());
            std::sort(pins.begin(), pins.end());
            pins.erase(std::unique(pins.begin(), pins.end()), pins.end());
            if (pins.size() > 1) {
                ownedPinStorage.push_back(std::move(pins));
                dedup.add(ownedPinStorage.back(), static_cast<uint64_t>(w));
            }
        }
    }
}

} // namespace detail_hgr_io

inline std::vector<std::array<uint64_t, 6>>
writeInitialGraphFromWeights(const Extractor &extract,
                             const std::vector<std::array<uint64_t, 6>> &weights,
                             const std::filesystem::path &folder,
                             const InitialGraphOptions &opts)
{
    // Preserve the accepted piece weights and phase-specific compute capacities.
    detail_hgr_io::DedupHyperedgeTable dedup;
    dedup.reserve(extract.model.values.size() + extract.model.pieces.size() / 2u + 64u);
    for (std::size_t p = 0; p < extract.model.pieces.size(); ++p)
        if (extract.model.pieces[p].atoms.size() > 1)
            dedup.add(extract.model.pieces[p].atoms, extract.hyperWeights.at(p));
    std::deque<std::vector<uint32_t>> ownedStatePins;
    detail_hgr_io::addStateCutEdgesToDedup(extract, opts.stateEdgeScale, dedup, ownedStatePins);
    const std::size_t edges = dedup.edges.size();
    const auto hgrPath = opts.outputHgrPath.empty() ? (folder / "initial.hgr") : opts.outputHgrPath;
    std::filesystem::create_directories(hgrPath.parent_path());
    {
        detail_hgr_io::BufferedFileWriter output(hgrPath);
        output.putUint(edges);
        output.putChar(' ');
        output.putUint(weights.size());
        output.putStr(" 11 6\n");
        const auto emitEdge = [&](std::span<const uint32_t> pins, uint32_t weight)
        {
            output.putUint(weight);
            for (const auto atom : pins) {
                output.putChar(' ');
                output.putUint(static_cast<uint64_t>(atom) + 1u);
            }
            output.putChar('\n');
        };
        for (const auto &e : dedup.edges)
            emitEdge(e.pins, detail_hgr_io::DedupHyperedgeTable::clampWeight(e.weight));
        for (const auto &load : weights)
        {
            for (std::size_t axis = 0; axis < 6; ++axis)
            {
                if (load[axis] > INT_MAX) throw std::runtime_error("six-axis node weight exceeds solver range");
                if (axis) output.putChar(' ');
                output.putUint(load[axis]);
            }
            output.putChar('\n');
        }
        output.close();
    }
    std::cout << "INITIAL_GRAPH path=" << hgrPath << " nodes=" << weights.size()
              << " edges=" << edges << " dimensions=6\n";

    if (opts.emitReducedGraph && opts.outputHgrPath.empty() && weights.size() >= opts.partitions && opts.partitions > 1)
    {
        const auto isolated = detail_isolate::selectOversizedNodes(
            weights, opts.partitions, opts.epsilonNum, opts.epsilonDen);
        const std::size_t nAtoms = weights.size();
        std::vector<uint8_t> isIso(nAtoms, 0u);
        for (uint32_t node : isolated) isIso.at(node) = 1u;

        // Heavy high-degree twin-atom super-vertex contraction (matching Mt-KaHyPar maxnet-ignore=1000):
        // Prevents >=1000-pin heavy cones from being ignored by the solver and scattered across all partitions.
        constexpr std::size_t kMinHeavyConeDeg = 1000u;
        constexpr uint32_t kMinHeavyConeWeight = 1000u;
        constexpr std::size_t kMinContractClusterAtoms = 1000u;
        std::vector<std::vector<uint32_t>> contractedGroups;
        std::size_t contractedAtomTotal = 0;
        if (nAtoms >= kMinContractClusterAtoms && opts.partitions > isolated.size() + 1u)
        {
            std::unordered_map<std::span<const uint32_t>, uint32_t,
                               detail_hgr_io::DedupHyperedgeTable::SpanHash,
                               detail_hgr_io::DedupHyperedgeTable::SpanEq> seenHeavy;
            std::vector<std::span<const uint32_t>> uniqueHeavy;
            for (std::size_t p = 0; p < extract.model.pieces.size(); ++p)
            {
                const auto &atoms = extract.model.pieces[p].atoms;
                if (atoms.size() < kMinHeavyConeDeg || extract.hyperWeights.at(p) < kMinHeavyConeWeight) continue;
                std::span<const uint32_t> sp(atoms.data(), atoms.size());
                auto [it, ins] = seenHeavy.emplace(sp, static_cast<uint32_t>(uniqueHeavy.size()));
                if (ins) uniqueHeavy.push_back(sp);
            }
            if (!uniqueHeavy.empty())
            {
                const uint64_t lanes = opts.partitions - static_cast<uint64_t>(isolated.size());
                std::array<uint64_t, 6> totOrd{};
                for (std::size_t a = 0; a < nAtoms; ++a)
                    if (!isIso[a])
                        for (std::size_t ax = 0; ax < 6; ++ax) totOrd[ax] += weights[a][ax];
                std::array<double, 6> cap{};
                for (std::size_t ax = 0; ax < 6; ++ax)
                {
                    const uint64_t ceilAvg = (totOrd[ax] + lanes - 1u) / lanes;
                    cap[ax] = static_cast<double>(ceilAvg) *
                              static_cast<double>(opts.epsilonDen + opts.epsilonNum) /
                              static_cast<double>(opts.epsilonDen);
                }
                auto maxRatio = [&](const std::array<uint64_t, 6> &w) -> double {
                    double r = 0.0;
                    for (std::size_t ax = 0; ax < 6; ++ax)
                        if (cap[ax] > 0.0) r = std::max(r, static_cast<double>(w[ax]) / cap[ax]);
                    return r;
                };

                std::vector<std::vector<uint32_t>> atomSig(nAtoms);
                for (uint32_t hid = 0; hid < uniqueHeavy.size(); ++hid)
                {
                    for (uint32_t a : uniqueHeavy[hid])
                    {
                        if (a < nAtoms && !isIso[a] && maxRatio(weights[a]) <= 0.30)
                            atomSig[a].push_back(hid);
                    }
                }
                std::map<std::vector<uint32_t>, std::vector<uint32_t>> bySig;
                for (std::size_t a = 0; a < nAtoms; ++a)
                {
                    if (!atomSig[a].empty()) bySig[atomSig[a]].push_back(static_cast<uint32_t>(a));
                }
                for (auto &[sig, atoms] : bySig)
                {
                    if (atoms.size() < kMinContractClusterAtoms) continue;
                    std::array<uint64_t, 6> sw{};
                    for (uint32_t a : atoms)
                        for (std::size_t ax = 0; ax < 6; ++ax) sw[ax] += weights[a][ax];
                    const double mr = maxRatio(sw);
                    const uint32_t chunks = (mr <= 0.80) ? 1u : static_cast<uint32_t>(std::ceil(mr / 0.55));
                    if (chunks == 1u)
                    {
                        contractedAtomTotal += atoms.size();
                        contractedGroups.push_back(std::move(atoms));
                        continue;
                    }
                    std::vector<std::vector<uint32_t>> cand(chunks);
                    std::vector<std::array<uint64_t, 6>> candW(chunks);
                    const std::size_t chunkSz = (atoms.size() + chunks - 1u) / chunks;
                    double worstR = 0.0;
                    for (uint32_t c = 0; c < chunks; ++c)
                    {
                        const std::size_t beg = static_cast<std::size_t>(c) * chunkSz;
                        const std::size_t end = std::min(atoms.size(), beg + chunkSz);
                        for (std::size_t i = beg; i < end; ++i)
                        {
                            cand[c].push_back(atoms[i]);
                            for (std::size_t ax = 0; ax < 6; ++ax) candW[c][ax] += weights[atoms[i]][ax];
                        }
                        worstR = std::max(worstR, maxRatio(candW[c]));
                    }
                    if (worstR > 0.88)
                    {
                        cand.assign(chunks, {});
                        candW.assign(chunks, {});
                        std::vector<uint32_t> sortedAtoms = atoms;
                        std::sort(sortedAtoms.begin(), sortedAtoms.end(), [&](uint32_t lhs, uint32_t rhs) {
                            const double rl = maxRatio(weights[lhs]);
                            const double rr = maxRatio(weights[rhs]);
                            if (rl != rr) return rl > rr;
                            return lhs < rhs;
                        });
                        for (uint32_t a : sortedAtoms)
                        {
                            uint32_t bestC = 0;
                            double bestAfter = 1e18;
                            for (uint32_t c = 0; c < chunks; ++c)
                            {
                                std::array<uint64_t, 6> tmpW = candW[c];
                                for (std::size_t ax = 0; ax < 6; ++ax) tmpW[ax] += weights[a][ax];
                                const double afterR = maxRatio(tmpW);
                                if (afterR < bestAfter)
                                {
                                    bestAfter = afterR;
                                    bestC = c;
                                }
                            }
                            cand[bestC].push_back(a);
                            for (std::size_t ax = 0; ax < 6; ++ax) candW[bestC][ax] += weights[a][ax];
                        }
                        worstR = 0.0;
                        for (uint32_t c = 0; c < chunks; ++c)
                        {
                            std::sort(cand[c].begin(), cand[c].end());
                            worstR = std::max(worstR, maxRatio(candW[c]));
                        }
                    }
                    if (worstR <= 0.95)
                    {
                        for (auto &grp : cand)
                        {
                            if (!grp.empty())
                            {
                                contractedAtomTotal += grp.size();
                                contractedGroups.push_back(std::move(grp));
                            }
                        }
                    }
                }
                std::sort(contractedGroups.begin(), contractedGroups.end(),
                          [](const auto &a, const auto &b) { return a.front() < b.front(); });
                const std::size_t remNodes =
                    contractedGroups.size() + (nAtoms - isolated.size() - contractedAtomTotal);
                if (remNodes < lanes)
                {
                    contractedGroups.clear();
                    contractedAtomTotal = 0;
                }
            }
        }

        std::vector<int32_t> dense(nAtoms, -1);
        std::vector<std::array<uint64_t, 6>> reducedWeights;
        reducedWeights.reserve(contractedGroups.size() + (nAtoms - isolated.size() - contractedAtomTotal));
        for (std::size_t g = 0; g < contractedGroups.size(); ++g)
        {
            std::array<uint64_t, 6> gw{};
            for (uint32_t node : contractedGroups[g])
            {
                dense.at(node) = static_cast<int32_t>(g + 1u);
                for (std::size_t ax = 0; ax < 6; ++ax) gw[ax] += weights[node][ax];
            }
            reducedWeights.push_back(gw);
        }
        for (std::size_t node = 0; node < nAtoms; ++node)
        {
            if (!isIso[node] && dense[node] < 0)
            {
                dense[node] = static_cast<int32_t>(reducedWeights.size() + 1u);
                reducedWeights.push_back(weights[node]);
            }
        }

        const auto reducedPath = folder / "reduced.hgr";
        std::size_t keptEdges = 0;
        {
            detail_hgr_io::BufferedFileWriter reducedOut(reducedPath);
            std::string blankHdr(127, ' ');
            blankHdr.push_back('\n');
            reducedOut.putStr(blankHdr);
            std::vector<uint32_t> remappedPins;
            if (contractedGroups.empty())
            {
                for (const auto &e : dedup.edges)
                {
                    const uint32_t cw = detail_hgr_io::DedupHyperedgeTable::clampWeight(e.weight);
                    remappedPins.clear();
                    for (const auto atom : e.pins)
                    {
                        const int32_t mapped = dense.at(atom);
                        if (mapped > 0) remappedPins.push_back(static_cast<uint32_t>(mapped));
                    }
                    if (remappedPins.size() >= 2)
                    {
                        reducedOut.putUint(cw);
                        for (uint32_t mp : remappedPins) {
                            reducedOut.putChar(' ');
                            reducedOut.putUint(mp);
                        }
                        reducedOut.putChar('\n');
                        ++keptEdges;
                    }
                }
            }
            else
            {
                struct VecHash {
                    std::size_t operator()(const std::vector<uint32_t> &v) const noexcept {
                        uint64_t h = 14695981039346656037ULL ^ (static_cast<uint64_t>(v.size()) * 0x9e3779b97f4a7c15ULL);
                        for (uint32_t x : v)
                            h ^= static_cast<uint64_t>(x) + 0x9e3779b97f4a7c15ULL + (h << 6) + (h >> 2);
                        return static_cast<std::size_t>(h);
                    }
                };
                std::vector<std::pair<std::vector<uint32_t>, uint64_t>> redEdges;
                std::unordered_map<std::vector<uint32_t>, std::size_t, VecHash> redIdx;
                redEdges.reserve(dedup.edges.size());
                redIdx.reserve(dedup.edges.size());
                for (const auto &e : dedup.edges)
                {
                    remappedPins.clear();
                    for (const auto atom : e.pins)
                    {
                        const int32_t mapped = dense.at(atom);
                        if (mapped > 0) remappedPins.push_back(static_cast<uint32_t>(mapped));
                    }
                    if (remappedPins.size() < 2) continue;
                    std::sort(remappedPins.begin(), remappedPins.end());
                    remappedPins.erase(std::unique(remappedPins.begin(), remappedPins.end()), remappedPins.end());
                    if (remappedPins.size() < 2) continue;
                    auto [it, ins] = redIdx.emplace(remappedPins, redEdges.size());
                    if (ins) redEdges.emplace_back(remappedPins, e.weight);
                    else redEdges[it->second].second += e.weight;
                }
                for (const auto &[pins, w] : redEdges)
                {
                    const uint32_t cw = detail_hgr_io::DedupHyperedgeTable::clampWeight(w);
                    reducedOut.putUint(cw);
                    for (uint32_t mp : pins) {
                        reducedOut.putChar(' ');
                        reducedOut.putUint(mp);
                    }
                    reducedOut.putChar('\n');
                    ++keptEdges;
                }
            }
            for (const auto &row : reducedWeights)
            {
                for (std::size_t axis = 0; axis < 6; ++axis) {
                    if (row[axis] > INT_MAX) throw std::runtime_error("reduced six-axis node weight exceeds solver range");
                    if (axis) reducedOut.putChar(' ');
                    reducedOut.putUint(row[axis]);
                }
                reducedOut.putChar('\n');
            }
            std::string hdr = std::to_string(keptEdges) + " " + std::to_string(reducedWeights.size()) + " 11 6";
            if (hdr.size() < 127) hdr.append(127 - hdr.size(), ' ');
            hdr.push_back('\n');
            reducedOut.seekAndWrite(0, hdr);
            reducedOut.close();
        }

        const auto isoJsonPath = folder / "isolation.json";
        std::ofstream isoOut(isoJsonPath, std::ios::out | std::ios::trunc);
        isoOut << "{\n"
               << "  \"nodes\": " << nAtoms << ",\n"
               << "  \"edges\": " << edges << ",\n"
               << "  \"remaining_nodes\": " << reducedWeights.size() << ",\n"
               << "  \"remaining_edges\": " << keptEdges << ",\n"
               << "  \"dimensions\": 6,\n"
               << "  \"partitions\": " << opts.partitions << ",\n"
               << "  \"isolated\": [";
        for (std::size_t i = 0; i < isolated.size(); ++i)
            isoOut << (i ? ", " : "") << isolated[i];
        isoOut << "],\n  \"isolated_weights\": [";
        for (std::size_t i = 0; i < isolated.size(); ++i)
        {
            isoOut << (i ? ", [" : "[");
            for (std::size_t axis = 0; axis < 6; ++axis)
                isoOut << (axis ? ", " : "") << weights[isolated[i]][axis];
            isoOut << "]";
        }
        if (!contractedGroups.empty())
        {
            isoOut << "],\n  \"contracted_groups\": [";
            for (std::size_t g = 0; g < contractedGroups.size(); ++g)
            {
                isoOut << (g ? ", [" : "[");
                for (std::size_t i = 0; i < contractedGroups[g].size(); ++i)
                    isoOut << (i ? ", " : "") << contractedGroups[g][i];
                isoOut << "]";
            }
        }
        isoOut << "]\n}\n";
        if (!isoOut) throw std::runtime_error("isolation.json output failed");
        std::cout << "REDUCED_GRAPH path=" << reducedPath << " remaining_nodes=" << reducedWeights.size()
                  << " remaining_edges=" << keptEdges << " isolated=" << isolated.size()
                  << " contracted_atoms=" << contractedAtomTotal
                  << " contracted_groups=" << contractedGroups.size() << '\n';
    }
    return weights;
}

inline std::vector<std::array<uint64_t, 6>>
writeInitialGraphWithOptions(const Extractor &extract, const arrival_context::Model &backend,
                             const std::filesystem::path &folder,
                             const InitialGraphOptions &opts)
{
    const auto weights = computeInitialGraphNodeWeights(extract, backend, folder, opts);
    return writeInitialGraphFromWeights(extract, weights, folder, opts);
}

inline void writeInitialGraph(const Extractor &extract, const arrival_context::Model &backend,
                              const std::filesystem::path &folder, uint32_t stateEdgeScale = 0)
{
    InitialGraphOptions opts;
    opts.stateEdgeScale = stateEdgeScale;
    writeInitialGraphWithOptions(extract, backend, folder, opts);
}

// Pure structural 1-axis HGR with uniform activity (1.0): uses RepCut kClosureAware + kGrhsimV1
// static operation weights directly without ActivitySchedule, trigger/guard stratification,
// static sparsity/depth decay, or PGO.
inline void writeStructuralUniformGraph(const Extractor &extract,
                                        const std::filesystem::path &folder,
                                        const InitialGraphOptions &opts)
{
    std::vector<uint64_t> allocated(extract.model.atomCount, 0u);
    for (std::size_t p = 0; p < extract.model.pieces.size(); ++p)
    {
        const auto &atoms = extract.model.pieces[p].atoms;
        if (atoms.empty()) continue;
        const uint64_t pw = extract.pieceWeights.at(p);
        const uint64_t q = pw / atoms.size();
        const uint64_t r = pw % atoms.size();
        const std::size_t start = p % atoms.size();
        for (std::size_t i = 0; i < atoms.size(); ++i)
        {
            allocated[atoms[(start + i) % atoms.size()]] += q + (i < r ? 1u : 0u);
        }
    }
    std::vector<std::array<uint64_t, 6>> weights6(extract.model.atomCount);
    uint64_t totalWeight = 0;
    for (std::size_t a = 0; a < extract.model.atomCount; ++a)
    {
        const uint64_t w = std::max<uint64_t>(1u, std::min<uint64_t>(allocated[a], static_cast<uint64_t>(INT_MAX)));
        weights6[a] = {w, 0u, 0u, 0u, 0u, 0u};
        totalWeight += w;
    }

    detail_hgr_io::DedupHyperedgeTable dedup;
    dedup.reserve(extract.model.values.size() + extract.model.pieces.size() / 2u + 64u);
    for (std::size_t p = 0; p < extract.model.pieces.size(); ++p)
        if (extract.model.pieces[p].atoms.size() > 1)
            dedup.add(extract.model.pieces[p].atoms, extract.hyperWeights.at(p));
    std::deque<std::vector<uint32_t>> ownedStatePins;
    detail_hgr_io::addStateCutEdgesToDedup(extract, opts.stateEdgeScale, dedup, ownedStatePins);
    const std::size_t edges = dedup.edges.size();
    const auto hgrPath = opts.outputHgrPath.empty() ? (folder / "initial.hgr") : opts.outputHgrPath;
    std::filesystem::create_directories(hgrPath.parent_path());
    {
        detail_hgr_io::BufferedFileWriter output(hgrPath);
        output.putUint(edges);
        output.putChar(' ');
        output.putUint(weights6.size());
        output.putStr(" 11\n");
        const auto emitEdge = [&](std::span<const uint32_t> pins, uint32_t weight)
        {
            output.putUint(weight);
            for (const auto atom : pins) {
                output.putChar(' ');
                output.putUint(static_cast<uint64_t>(atom) + 1u);
            }
            output.putChar('\n');
        };
        for (const auto &e : dedup.edges)
            emitEdge(e.pins, detail_hgr_io::DedupHyperedgeTable::clampWeight(e.weight));
        for (const auto &load : weights6)
        {
            output.putUint(load[0]);
            output.putChar('\n');
        }
        output.close();
    }
    std::cout << "INITIAL_GRAPH path=" << hgrPath << " nodes=" << weights6.size()
              << " edges=" << edges << " dimensions=1 total_weight=" << totalWeight << '\n';

    if (opts.emitReducedGraph && opts.outputHgrPath.empty() && weights6.size() >= opts.partitions && opts.partitions > 1)
    {
        const auto isolated = detail_isolate::selectOversizedNodes(
            weights6, opts.partitions, opts.epsilonNum, opts.epsilonDen);
        std::vector<int32_t> dense(weights6.size(), -1);
        std::vector<uint32_t> remaining;
        remaining.reserve(weights6.size() - isolated.size());
        {
            std::vector<uint8_t> isIso(weights6.size(), 0u);
            for (uint32_t node : isolated) isIso.at(node) = 1u;
            for (uint32_t node = 0; node < weights6.size(); ++node)
            {
                if (!isIso[node])
                {
                    dense[node] = static_cast<int32_t>(remaining.size() + 1u);
                    remaining.push_back(node);
                }
            }
        }

        const auto reducedPath = folder / "reduced.hgr";
        std::size_t keptEdges = 0;
        {
            detail_hgr_io::BufferedFileWriter reducedOut(reducedPath);
            std::string blankHdr(127, ' ');
            blankHdr.push_back('\n');
            reducedOut.putStr(blankHdr);
            std::vector<uint32_t> remappedPins;
            auto emitReducedEdge = [&](const auto &pins, uint32_t weight)
            {
                remappedPins.clear();
                for (const auto atom : pins)
                {
                    const int32_t mapped = dense.at(atom);
                    if (mapped > 0) remappedPins.push_back(static_cast<uint32_t>(mapped));
                }
                if (remappedPins.size() >= 2)
                {
                    reducedOut.putUint(weight);
                    for (uint32_t mp : remappedPins) {
                        reducedOut.putChar(' ');
                        reducedOut.putUint(mp);
                    }
                    reducedOut.putChar('\n');
                    ++keptEdges;
                }
            };
            for (const auto &e : dedup.edges)
                emitReducedEdge(e.pins, detail_hgr_io::DedupHyperedgeTable::clampWeight(e.weight));
            for (uint32_t node : remaining)
            {
                reducedOut.putUint(weights6[node][0]);
                reducedOut.putChar('\n');
            }
            std::string hdr = std::to_string(keptEdges) + " " + std::to_string(remaining.size()) + " 11";
            if (hdr.size() < 127) hdr.append(127 - hdr.size(), ' ');
            hdr.push_back('\n');
            reducedOut.seekAndWrite(0, hdr);
            reducedOut.close();
        }

        const auto isoJsonPath = folder / "isolation.json";
        std::ofstream isoOut(isoJsonPath, std::ios::out | std::ios::trunc);
        isoOut << "{\n"
               << "  \"nodes\": " << weights6.size() << ",\n"
               << "  \"edges\": " << edges << ",\n"
               << "  \"remaining_nodes\": " << remaining.size() << ",\n"
               << "  \"remaining_edges\": " << keptEdges << ",\n"
               << "  \"dimensions\": 1,\n"
               << "  \"partitions\": " << opts.partitions << ",\n"
               << "  \"isolated\": [";
        for (std::size_t i = 0; i < isolated.size(); ++i)
            isoOut << (i ? ", " : "") << isolated[i];
        isoOut << "],\n  \"isolated_weights\": [";
        for (std::size_t i = 0; i < isolated.size(); ++i)
            isoOut << (i ? ", [" : "[") << weights6[isolated[i]][0] << "]";
        isoOut << "]\n}\n";
        if (!isoOut) throw std::runtime_error("isolation.json output failed");
        std::cout << "REDUCED_GRAPH path=" << reducedPath << " remaining_nodes=" << remaining.size()
                  << " remaining_edges=" << keptEdges << " isolated=" << isolated.size() << '\n';
    }
}
