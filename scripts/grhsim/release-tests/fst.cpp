#include "fstapi.h"

#include <cstdio>
#include <cstring>
#include <memory>

int main(int argc, char** argv) {
    if (argc != 2) return 1;
    std::unique_ptr<fstReaderContext, decltype(&fstReaderClose)> file(fstReaderOpen(argv[1]), fstReaderClose);
    auto* reader = file.get();
    if (!reader || fstReaderGetStartTime(reader) != 10 || fstReaderGetEndTime(reader) != 30) {
        std::fprintf(stderr, "Invalid FST file or time range\n");
        return 1;
    }
    while (const auto* item = fstReaderIterateHier(reader)) {
        if (item->htyp != FST_HT_VAR || std::strcmp(item->u.var.name, "count") != 0) continue;
        if (item->u.var.length != 8) return 1;
        const auto count = item->u.var.handle;
        char bits[9];
        auto value = [&](unsigned time, const char* expected) {
            const auto* actual = fstReaderGetValueFromHandleAtTime(reader, time, count, bits);
            return actual && std::strcmp(actual, expected) == 0;
        };
        if (value(10, "00000000") && value(20, "00000000") && value(30, "00000011")) return 0;
        break;
    }
    std::fprintf(stderr, "Missing or incorrect FST values for count\n");
    return 1;
}
