#pragma once
#include "fine_guard_classification.hpp"
#include "static_sparsity_prior.hpp"
#include <charconv>
#include <climits>
#include <cmath>
#include <cstdio>
#include <cstring>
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

    void add(std::span<const uint32_t> sortedUniquePins, uint32_t weight) {
        if (sortedUniquePins.size() <= 1 || weight == 0) return;
        auto [it, inserted] = indexByPins.emplace(sortedUniquePins, edges.size());
        if (inserted) {
            edges.push_back({sortedUniquePins, static_cast<uint64_t>(weight)});
        } else {
            edges[it->second].weight += static_cast<uint64_t>(weight);
        }
    }

    static uint32_t clampWeight(uint64_t w) noexcept {
        return static_cast<uint32_t>(std::min<uint64_t>(std::max<uint64_t>(1ULL, w),
                                                        static_cast<uint64_t>(INT_MAX)));
    }
};

} // namespace detail_hgr_io

inline std::vector<std::array<uint64_t, 6>>
writeInitialGraphFromWeights(const Extractor &extract,
                             const std::vector<std::array<uint64_t, 6>> &weights,
                             const std::filesystem::path &folder,
                             const InitialGraphOptions &opts)
{
    // Preserve the accepted piece weights and phase-specific compute capacities.
    wolvrix::lib::transform::RepcutAssignmentModel commModel;
    commModel.adapter = "grhsim32-state-cuts-v1";
    commModel.atomCount = extract.model.atomCount;
    commModel.featureNames = {"unused"};
    commModel.values = extract.model.values;
    commModel.inferredOwners = extract.model.inferredOwners;
    RepcutAssignmentEvaluator normalized(std::move(commModel));
    std::vector<std::pair<std::vector<uint32_t>, uint32_t>> valueEdges;
    for (const auto &value : normalized.model().values)
    {
        auto pins = grhsim32::stateCutPins(value, normalized.model(), opts.stateEdgeScale);
        if (pins.size() > 1)
            valueEdges.emplace_back(std::move(pins), grhsim32::stateCutWeight(value.width, opts.stateEdgeScale));
    }
    detail_hgr_io::DedupHyperedgeTable dedup;
    dedup.reserve(valueEdges.size() + extract.model.pieces.size() / 2u + 64u);
    for (std::size_t p = 0; p < extract.model.pieces.size(); ++p)
        if (extract.model.pieces[p].atoms.size() > 1)
            dedup.add(extract.model.pieces[p].atoms, extract.hyperWeights.at(p));
    for (const auto &[pins, weight] : valueEdges)
        dedup.add(pins, weight);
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
        std::vector<int32_t> dense(weights.size(), -1);
        std::vector<uint32_t> remaining;
        remaining.reserve(weights.size() - isolated.size());
        {
            std::vector<uint8_t> isIso(weights.size(), 0u);
            for (uint32_t node : isolated) isIso.at(node) = 1u;
            for (uint32_t node = 0; node < weights.size(); ++node)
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
                for (std::size_t axis = 0; axis < 6; ++axis) {
                    if (axis) reducedOut.putChar(' ');
                    reducedOut.putUint(weights[node][axis]);
                }
                reducedOut.putChar('\n');
            }
            std::string hdr = std::to_string(keptEdges) + " " + std::to_string(remaining.size()) + " 11 6";
            if (hdr.size() < 127) hdr.append(127 - hdr.size(), ' ');
            hdr.push_back('\n');
            reducedOut.seekAndWrite(0, hdr);
            reducedOut.close();
        }

        const auto isoJsonPath = folder / "isolation.json";
        std::ofstream isoOut(isoJsonPath, std::ios::out | std::ios::trunc);
        isoOut << "{\n"
               << "  \"nodes\": " << weights.size() << ",\n"
               << "  \"edges\": " << edges << ",\n"
               << "  \"remaining_nodes\": " << remaining.size() << ",\n"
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
        isoOut << "]\n}\n";
        if (!isoOut) throw std::runtime_error("isolation.json output failed");
        std::cout << "REDUCED_GRAPH path=" << reducedPath << " remaining_nodes=" << remaining.size()
                  << " remaining_edges=" << keptEdges << " isolated=" << isolated.size() << '\n';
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

