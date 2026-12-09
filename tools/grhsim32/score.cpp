// Score all portfolio assignments in one streaming pass over the full graph.
#include "communication_score.hpp"
#include "repcut_grhsim_assignment_io.hpp"
#include <algorithm>
#include <filesystem>
#include <optional>
#include <charconv>
#include <map>
#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <vector>

namespace
{
uint32_t unsignedArgument(std::string_view text, uint32_t maximum)
{
    uint32_t value{};
    auto parsed = std::from_chars(text.data(), text.data() + text.size(), value);
    if (parsed.ec != std::errc{} || parsed.ptr != text.data() + text.size() || value > maximum)
        throw std::runtime_error("invalid unsigned argument: " + std::string(text));
    return value;
}
template <typename T> void writeArray(std::ostream &out, const T &seq)
{
    out << '[';
    bool first = true;
    for (const auto v : seq)
    {
        if (!first)
            out << ',';
        out << v;
        first = false;
    }
    out << ']';
}

void writeCommunicationScore(std::ostream &out, const std::filesystem::path &directory, std::size_t index,
                             uint64_t cost, uint64_t pieceCost, bool feasible,
                             const grhsim32::CutExposure &result, const std::array<uint64_t, 6> &capacities,
                             const std::array<uint64_t, 6> &maxima)
{
    std::ofstream modules(directory / ("sources-" + std::to_string(index) + ".tsv"));
    modules << "module\tvalues\tbits\tdelivered_bits\n";
    for (const auto &[name, source] : result.modules)
        modules << name << '\t' << source.values << '\t' << source.bits << '\t' << source.deliveredBits
                << '\n';
    if (!modules)
        throw std::runtime_error("cannot write module attribution");

    out << "{\"index\":" << index << ",\"km1\":" << cost << ",\"piece_km1\":" << pieceCost
        << ",\"capacity_feasible\":" << (feasible ? "true" : "false") << ",\"total_words\":" << result.words
        << ",\"max_part_sent_words\":" << *std::max_element(result.sent.begin(), result.sent.end())
        << ",\"max_part_recv_words\":" << *std::max_element(result.received.begin(), result.received.end())
        << ",\"wide_words\":" << result.wideWords << ",\"physical_packets\":" << result.sources
        << ",\"packet_deliveries\":" << result.deliveries << ",\"unique_cut_values\":" << result.cutValues
        << ",\"logical_cut_bits\":" << result.logicalBits << ",\"delivered_bits\":" << result.deliveredBits;
    out << ",\"boundary_source_concats\":" << result.sourceConcats
        << ",\"boundary_receiver_slices\":" << result.receiverSlices
        << ",\"boundary_source_slices\":" << result.sourceSlices
        << ",\"boundary_receiver_joins\":" << result.receiverJoins;
    out << ",\"capacity\":";
    writeArray(out, capacities);
    out << ",\"ordinary_max_load\":";
    writeArray(out, maxima);
    out << ",\"sent_words\":";
    writeArray(out, result.sent);
    out << ",\"recv_words\":";
    writeArray(out, result.received);
    out << ",\"sent_wide_words\":";
    writeArray(out, result.wideSent);
    out << ",\"recv_wide_words\":";
    writeArray(out, result.wideReceived);
    out << "}\n";
}
} // namespace
int main(int argc, char **argv)
{
    try
    {
        if (argc < 4)
            throw std::runtime_error("usage: score graph.hgr isolated_count [--communication model_dir "
                                     "max_bundle_bits report_dir] assignment [...]");
        const auto isolated = unsignedArgument(argv[2], 31);
        const bool communication = std::string_view(argv[3]) == "--communication";
        const int first = communication ? 7 : 3;
        if (argc <= first)
            throw std::runtime_error("missing assignment or communication model/cap/report directory");
        std::optional<wolvrix::lib::transform::RepcutAssignmentEvaluator> evaluator;
        std::map<uint64_t, std::string> origins;
        std::size_t pieceEdges = 0;
        uint32_t cap = 0;
        std::filesystem::path directory;
        if (communication)
        {
            const std::filesystem::path source(argv[4]);
            cap = unsignedArgument(argv[5], INT32_MAX);
            directory = argv[6];
            std::filesystem::create_directories(directory);
            evaluator.emplace(grhsim32::readAssignmentModel(source / "communication.txtdata"));
            if (!(std::ifstream(source / "communication-piece-count.txt") >> pieceEdges))
                throw std::runtime_error("invalid piece edge count");
            std::ifstream file(source / "communication-origins.tsv");
            uint64_t key;
            std::string origin;
            while (file >> key && std::getline(file, origin))
            {
                if (origin.empty() || origin.front() != '\t' ||
                    !origins.emplace(key, origin.substr(1)).second)
                    throw std::runtime_error("invalid value origin");
            }
            if (!file.eof() || origins.size() != evaluator->model().values.size())
                throw std::runtime_error("incomplete origin map");
        }
        std::ifstream graph(argv[1]);
        std::size_t edges, nodes, format, dimensions;
        if (!(graph >> edges >> nodes >> format >> dimensions) || format != 11 || dimensions != 6 || !nodes)
            throw std::runtime_error("cannot read graph");
        std::vector<std::vector<uint32_t>> labels(argc - first, std::vector<uint32_t>(nodes));
        for (int i = first; i < argc; ++i)
        {
            std::ifstream input(argv[i]);
            for (auto &label : labels[i - first])
                if (!(input >> label) || label >= 32)
                    throw std::runtime_error("cannot read assignment");
            std::string extra;
            if (input >> extra)
                throw std::runtime_error("extra assignment labels");
        }
        if (communication && (nodes != evaluator->model().atomCount || pieceEdges > edges))
            throw std::runtime_error("HGR and transfer model differ");
        std::vector<uint64_t> costs(labels.size()), pieceCosts(labels.size());
        std::string line;
        std::getline(graph, line);
        for (std::size_t edge = 0; edge < edges; ++edge)
        {
            if (!std::getline(graph, line))
                throw std::runtime_error("cannot read edge");
            std::istringstream row(line);
            uint64_t weight;
            if (!(row >> weight))
                throw std::runtime_error("invalid edge weight");
            std::vector<uint64_t> parts(labels.size());
            uint32_t pin;
            while (row >> pin)
                for (std::size_t i = 0; i < labels.size(); ++i)
                    parts[i] |= uint64_t{1} << labels[i].at(pin - 1);
            for (std::size_t i = 0; i < parts.size(); ++i)
            {
                if (!parts[i])
                    throw std::runtime_error("empty edge");
                const auto cost = weight * (__builtin_popcountll(parts[i]) - 1);
                costs[i] += cost;
                if (edge < pieceEdges)
                    pieceCosts[i] += cost;
            }
        }
        std::vector<std::vector<std::array<uint64_t, 6>>> loads(labels.size(),
                                                                std::vector<std::array<uint64_t, 6>>(32));
        std::array<uint64_t, 6> totals{};
        for (std::size_t node = 0; node < nodes; ++node)
            for (std::size_t axis = 0; axis < 6; ++axis)
            {
                uint64_t weight;
                if (!(graph >> weight))
                    throw std::runtime_error("cannot read node weight");
                if (labels[0][node] >= isolated)
                    totals[axis] += weight;
                for (std::size_t i = 0; i < labels.size(); ++i)
                {
                    const auto part = labels[i][node];
                    if ((part < isolated || labels[0][node] < isolated) && part != labels[0][node])
                        throw std::runtime_error("isolated vertex moved");
                    if (part >= isolated)
                        loads[i][part][axis] += weight;
                }
            }
        std::array<uint64_t, 6> capacities{};
        const auto count = 32 - isolated;
        for (std::size_t axis = 0; axis < capacities.size(); ++axis)
            capacities[axis] = ((totals[axis] + count - 1) / count) * 105 / 100;
        for (std::size_t i = 0; i < costs.size(); ++i)
        {
            std::array<uint64_t, 6> maxima{};
            bool feasible = true;
            for (std::size_t axis = 0; axis < maxima.size(); ++axis)
            {
                for (std::size_t part = isolated; part < 32; ++part)
                    maxima[axis] = std::max(maxima[axis], loads[i][part][axis]);
                feasible &= maxima[axis] <= capacities[axis];
            }
            if (!communication)
            {
                std::cout << i << ' ' << costs[i] << ' ' << feasible << '\n';
                continue;
            }
            const auto result = grhsim32::cutExposure(evaluator->evaluate(labels[i], 32), cap, origins);
            writeCommunicationScore(std::cout, directory, i, costs[i], pieceCosts[i], feasible, result,
                                    capacities, maxima);
        }
    }
    catch (const std::exception &error)
    {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
