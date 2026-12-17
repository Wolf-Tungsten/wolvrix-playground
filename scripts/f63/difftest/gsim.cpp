/***************************************************************************************
* Copyright (c) 2025 Institute of Computing Technology, Chinese Academy of Sciences
*
* DiffTest is licensed under Mulan PSL v2.
* You can use this software according to the terms and conditions of the Mulan PSL v2.
* You may obtain a copy of Mulan PSL v2 at:
*          http://license.coscl.org.cn/MulanPSL2
*
* THIS SOFTWARE IS PROVIDED ON AN "AS IS" BASIS, WITHOUT WARRANTIES OF ANY KIND,
* EITHER EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO NON-INFRINGEMENT,
* MERCHANTABILITY OR FIT FOR A PARTICULAR PURPOSE.
*
* See the Mulan PSL v2 for more details.
***************************************************************************************/

#include "simulator.h"
#if WOLVRIX_GRHSIM_SNAPSHOT
#include "difftest.h"
#include "flash.h"
#include "goldenmem.h"
#include "ram.h"
#include <algorithm>
#include <array>
#include <fstream>
#include <linux/fs.h>
#include <sys/ioctl.h>
#include <type_traits>
#include <zlib.h>

#ifdef WITH_DRAMSIM3
void grh_dram_save(const std::function<void(void *, size_t)> &);
void grh_dram_load(const std::function<void(void *, size_t)> &);
#endif

namespace {
// A snapshot is a stream of length-prefixed zlib blocks. Keep only compressed
// bytes in the two rolling slots, even when guest, reference and golden RAM
// are much larger. Each block has its own checksum.
constexpr size_t block_size = 1 << 20;
constexpr char magic[] = "GRHSIM-DIFFTEST-v3";
using Transfer = std::function<void(void *, size_t)>;

// These are local checkpoints of a specific emulator and NEMU build.
using FileIdentity = std::array<uint64_t, 2>;
FileIdentity identity(const char *path) {
  std::ifstream input(path, std::ios::binary);
  FileIdentity result{};
  unsigned char buffer[65536];
  while (input) {
    input.read(reinterpret_cast<char *>(buffer), sizeof(buffer));
    result[0] += input.gcount();
    result[1] = crc32(result[1], buffer, input.gcount());
  }
  if (!input.eof() || input.bad() || !result[0]) throw std::runtime_error("Cannot identify GRHSIM snapshot input");
  return result;
}

void snapshot_identity(const Transfer &transfer) {
  const auto binary = identity("/proc/self/exe");
  FileIdentity reference{};
  if (auto proxy = difftest[0]->proxy) {
    Dl_info info{};
    if (!dladdr(reinterpret_cast<void *>(proxy->ref_regcpy), &info) || !info.dli_fname)
      throw std::runtime_error("Cannot identify NEMU library");
    reference = identity(info.dli_fname);
    // F63 ready-to-run 05f8ea68. The NEMU store event ABI below belongs to this build.
    if (reference != FileIdentity{1511392, 0xb37b8dce})
      throw std::runtime_error("GRHSIM snapshots require the F63 NEMU library");
  }
  const std::array<uint64_t, 8> expected{
      binary[0], binary[1], reference[0], reference[1], simMemory->get_size(), simMemory->get_img_size(), flash_dev.img_size,
      crc32_z(0, reinterpret_cast<const uint8_t *>(flash_dev.base), flash_dev.size)};
  auto header = expected;
  transfer(header.data(), sizeof(header));
  if (header != expected) throw std::runtime_error("Incompatible GRHSIM snapshot build, reference, RAM or flash");
}

// All four F63 RAM images are anonymous, private mmap regions. The default
// image spans nearly 8 TiB. Reading every byte would fault in empty pages.
template <bool loading>
void sparse_memory(const Transfer &transfer, void *memory, uint64_t size) {
  auto base = static_cast<uint8_t *>(memory);
  if (!base || memory == MAP_FAILED || !size) throw std::runtime_error("Invalid GRHSIM snapshot RAM");
  if (loading) {
    // Discard startup image data, including pages that became zero before save.
    if (madvise(base, size, MADV_DONTNEED)) throw std::runtime_error("Cannot reset GRHSIM snapshot RAM");
    uint64_t next = 0;
    for (;;) {
      uint64_t offset, bytes;
      transfer(&offset, sizeof(offset));
      if (offset == size) return;
      transfer(&bytes, sizeof(bytes));
      if (offset < next || offset >= size || !bytes || bytes > size - offset)
        throw std::runtime_error("Invalid GRHSIM snapshot RAM range");
      transfer(base + offset, bytes);
      next = offset + bytes;
    }
  }

  auto save = [&](uint64_t offset, uint64_t bytes) {
    transfer(&offset, sizeof(offset));
    transfer(&bytes, sizeof(bytes));
    transfer(base + offset, bytes);
  };
  if (size <= (UINT64_C(256) << 20)) {
    save(0, size);
  } else {
#ifdef PAGEMAP_SCAN
    std::unique_ptr<FILE, decltype(&fclose)> file(fopen("/proc/self/pagemap", "rb"), fclose);
    if (!file) throw std::runtime_error("Cannot open pagemap for GRHSIM snapshot");
    page_region regions[256];
    const auto begin = reinterpret_cast<uintptr_t>(base);
    pm_scan_arg scan{};
    scan.size = sizeof(scan);
    scan.start = begin;
    scan.end = begin + size;
    scan.vec = reinterpret_cast<uintptr_t>(regions);
    scan.vec_len = sizeof(regions) / sizeof(regions[0]);
    scan.return_mask = scan.category_anyof_mask = PAGE_IS_PRESENT | PAGE_IS_SWAPPED;
    while (scan.start < scan.end) {
      int found = ioctl(fileno(file.get()), PAGEMAP_SCAN, &scan);
      if (found < 0 || scan.walk_end <= scan.start)
        throw std::runtime_error("GRHSIM sparse snapshot requires Linux PAGEMAP_SCAN");
      for (int i = 0; i < found; ++i) {
        const auto &region = regions[i];
        save(region.start - begin, std::min(region.end, scan.end) - region.start);
      }
      scan.start = scan.walk_end;
    }
#else
    throw std::runtime_error("GRHSIM sparse snapshot requires Linux PAGEMAP_SCAN headers");
#endif
  }
  transfer(&size, sizeof(size));
}

template <bool loading>
void reference_memory(const Transfer &transfer, RefProxy &proxy) {
  const auto size = *proxy.snapshot_symbol<const uint64_t *>("MEMORY_SIZE");
  if (size != simMemory->get_size()) throw std::runtime_error("NEMU and DUT RAM sizes differ");
  auto get_pmem = proxy.snapshot_symbol<uint8_t *(*)()>("get_pmem");
  sparse_memory<loading>(transfer, get_pmem(), size);

  // A retired store can still await verification against an RTL event. Rotate
  // the queue once when saving to leave NEMU in the original order.
  struct Store {
    uint64_t address, data;
    uint8_t mask;
    uint64_t pc;
  };
  static_assert(sizeof(Store) == 32, "F63 NEMU Store ABI mismatch");
  auto count = proxy.snapshot_symbol<size_t (*)()>("store_queue_size");
  auto overflow = proxy.snapshot_symbol<bool (*)()>("store_queue_overflow");
  auto front = proxy.snapshot_symbol<Store (*)()>("store_queue_front");
  auto pop = proxy.snapshot_symbol<void (*)()>("store_queue_pop");
  auto push = proxy.snapshot_symbol<void (*)(Store)>("store_queue_push");
  size_t pending = count();
  if (overflow() || (loading && pending)) throw std::runtime_error("Invalid NEMU store queue state");
  transfer(&pending, sizeof(pending));
  if (pending > 65535) throw std::runtime_error("Invalid NEMU store count");
  for (size_t i = 0; i < pending; ++i) {
    Store item{};
    if (!loading) {
      item = front();
      pop();
      push(item);
    }
    transfer(&item.address, sizeof(item.address));
    transfer(&item.data, sizeof(item.data));
    transfer(&item.mask, sizeof(item.mask));
    transfer(&item.pc, sizeof(item.pc));
    if (loading) push(item);
  }
  if (count() != pending || overflow()) throw std::runtime_error("Cannot restore NEMU store queue");
}

struct Slot {
  std::string path;
  std::vector<uint8_t> bytes;

  void append(const uint8_t *block, size_t size) {
    const size_t pos = bytes.size();
    uLongf length = compressBound(size);
    bytes.resize(pos + sizeof(uint32_t) + length);
    if (compress2(bytes.data() + pos + sizeof(uint32_t), &length, block, size, Z_BEST_SPEED) != Z_OK)
      throw std::runtime_error("GRHSIM snapshot compression failed");
    const uint32_t encoded = length;
    memcpy(bytes.data() + pos, &encoded, sizeof(encoded));
    bytes.resize(pos + sizeof(encoded) + length);
  }

  void save() {
    if (bytes.empty()) return;
    std::string tmp = path + ".XXXXXX";
    int fd = mkstemp(&tmp[0]);
    if (fd < 0) throw std::runtime_error("Cannot create GRHSIM snapshot " + path);
    FILE *out = fdopen(fd, "wb");
    const uint32_t crc = crc32_z(0, bytes.data(), bytes.size());
    bool ok = out && fwrite(&crc, sizeof(crc), 1, out) == 1 && fwrite(bytes.data(), 1, bytes.size(), out) == bytes.size();
    if (out) ok = fclose(out) == 0 && ok;
    else close(fd);
    if (!ok || rename(tmp.c_str(), path.c_str())) {
      unlink(tmp.c_str());
      throw std::runtime_error("Cannot save GRHSIM snapshot " + path);
    }
    Info("Saved GRHSIM snapshot to %s\n", path.c_str());
    bytes.clear();
  }
};

struct Reader {
  std::ifstream file;
  std::vector<uint8_t> encoded;
  std::array<uint8_t, block_size> block;
  size_t pos = 0;
  uLongf length = 0;

  explicit Reader(const char *path) : file(path, std::ios::binary), encoded(compressBound(block_size)) {
    if (!file) throw std::runtime_error(std::string("Cannot open GRHSIM snapshot ") + path);
    // Check the entire stream before mutating the DUT, reference or devices.
    uint32_t expected, crc = 0;
    if (!file.read(reinterpret_cast<char *>(&expected), sizeof(expected)))
      throw std::runtime_error("Truncated GRHSIM snapshot header");
    while (file) {
      file.read(reinterpret_cast<char *>(block.data()), block.size());
      crc = crc32(crc, block.data(), file.gcount());
    }
    if (!file.eof() || file.bad() || crc != expected) throw std::runtime_error("GRHSIM snapshot checksum mismatch");
    file.clear();
    file.seekg(sizeof(expected));
  }

  void read(void *data, size_t size) {
    auto dst = static_cast<uint8_t *>(data);
    while (size) {
      if (pos == length) {
        uint32_t n;
        if (!file.read(reinterpret_cast<char *>(&n), sizeof(n)) || n > encoded.size() ||
            !file.read(reinterpret_cast<char *>(encoded.data()), n))
          throw std::runtime_error("Truncated or invalid GRHSIM snapshot");
        uLong consumed = n;
        length = block.size();
        if (uncompress2(block.data(), &length, encoded.data(), &consumed) != Z_OK || !length || consumed != n)
          throw std::runtime_error("Corrupt GRHSIM snapshot block");
        pos = 0;
      }
      size_t n = std::min(size, size_t(length - pos));
      memcpy(dst, block.data() + pos, n);
      pos += n;
      size -= n;
      dst += n;
    }
  }

  void finish() {
    if (pos != length || file.peek() != EOF || file.bad())
      throw std::runtime_error("Invalid GRHSIM snapshot end");
  }
};

static_assert(NUM_CORES == 1 && CONFIG_DIFFTEST_ZONESIZE == 1 && CONFIG_DIFFTEST_BUFLEN == 1,
              "GRHSIM snapshots require the single-core F63 Difftest harness");
#if defined(CONFIG_DIFFTEST_AMUCTRLEVENT) || defined(CONFIG_DIFFTEST_STOREHASHEVENT) || \
    defined(CONFIG_DIFFTEST_MSYNCEVENT) || defined(CONFIG_DIFFTEST_SQUASH)
#error "Snapshot requires the F63 Difftest event set"
#endif

// Only the pointer-free value state is copied as bytes. Pending events are
// reconstructed separately. Recent diagnostic history belongs to the new run.
template <bool loading>
void diff_state(const std::function<void(void *, size_t)> &transfer) {
  auto diff = difftest[0];
  auto &state = diff->snapshot_state();
  static_assert(std::is_trivially_copyable<DiffStateValues>::value, "Snapshot requires plain DiffStateValues");
  static_assert(std::is_trivially_copyable<DiffTestState>::value, "Snapshot requires plain DiffTestState");
  transfer(diff->dut, sizeof(*diff->dut));
  transfer(static_cast<DiffStateValues *>(&state), sizeof(DiffStateValues));
  if (loading) state.dump_commit_trace = false;
#ifdef CONFIG_DIFFTEST_STOREEVENT
  auto &stores = state.store_event_queue;
  size_t count = stores.size();
  transfer(&count, sizeof(count));
  if (loading) {
    stores = {};
    while (count--) {
      DiffState::StoreCommit item;
      transfer(&item, sizeof(item));
      stores.push(item);
    }
  } else {
    auto pending = stores;
    while (!pending.empty()) {
      transfer(&pending.front(), sizeof(pending.front()));
      pending.pop();
    }
  }
#endif
#ifdef CONFIG_DIFFTEST_CMOINVALEVENT
  auto &invalidations = state.cmo_inval_event_set;
  size_t entries = invalidations.size();
  transfer(&entries, sizeof(entries));
  if (loading) {
    invalidations.clear();
    while (entries--) {
      uint64_t addr;
      transfer(&addr, sizeof(addr));
      invalidations.insert(addr);
    }
  } else {
    for (auto addr : invalidations) transfer(&addr, sizeof(addr));
  }
#endif
  sparse_memory<loading>(transfer, simMemory->as_ptr(), simMemory->get_size());
  if (diff->proxy) {
    reference_memory<loading>(transfer, *diff->proxy);
    sparse_memory<loading>(transfer, pmem, simMemory->get_size());
    sparse_memory<loading>(transfer, pmem_flag, simMemory->get_size());
  }
}
} // namespace

struct GsimSim::Snapshots {
  Slot slots[2];
  unsigned next = 0;
  std::array<uint8_t, block_size> block;
  size_t used = 0;
  std::unique_ptr<Reader> reader;

  void write(void *data, size_t size) {
    auto src = static_cast<const uint8_t *>(data);
    while (size) {
      size_t n = std::min(size, block.size() - used);
      memcpy(block.data() + used, src, n);
      used += n;
      src += n;
      size -= n;
      if (used == block.size()) flush();
    }
  }

  void flush() {
    if (used) slots[next].append(block.data(), used);
    used = 0;
  }
};

void GsimSim::snapshot_init() {
  snapshots.reset(new Snapshots);
}

void GsimSim::snapshot_save(int index) {
  if (index < -1 || index > 1) throw std::runtime_error("Invalid GRHSIM snapshot slot");
  if (index >= 0) {
    snapshots->slots[index].save();
    return;
  }
  // next is the oldest slot. A fixed path must end up with the latest image.
  snapshots->slots[snapshots->next].save();
  snapshots->slots[snapshots->next ^ 1].save();
}

std::function<void(void *, size_t)> GsimSim::snapshot_take() {
  auto &slot = snapshots->slots[snapshots->next];
  slot.bytes.clear();
  const char *path = getenv("GRHSIM_SNAPSHOT_PATH");
  slot.path = path && *path ? path : create_noop_filename(".snapshot");
  auto write = [this](void *data, size_t size) { snapshots->write(data, size); };
  char header[sizeof(magic)];
  memcpy(header, magic, sizeof(header));
  write(header, sizeof(header));
  snapshot_identity(write);
  dut->save_snapshot(write);
  return write;
}

void GsimSim::save_extra_state(const std::function<void(void *, size_t)> &write) {
  diff_state<false>(write);
#ifdef WITH_DRAMSIM3
  grh_dram_save(write);
#endif
  snapshots->flush();
  snapshots->next ^= 1;
}

std::function<void(void *, size_t)> GsimSim::snapshot_load(const char *filename) {
  snapshots->reader.reset(new Reader(filename));
  auto read = [this](void *data, size_t size) { snapshots->reader->read(data, size); };
  char header[sizeof(magic)];
  read(header, sizeof(header));
  if (memcmp(header, magic, sizeof(header))) throw std::runtime_error("Wrong GRHSIM snapshot format");
  snapshot_identity(read);
  dut->load_snapshot(read);
  return read;
}

void GsimSim::load_extra_state(const std::function<void(void *, size_t)> &read) {
  diff_state<true>(read);
#ifdef WITH_DRAMSIM3
  grh_dram_load(read);
#endif
  snapshots->reader->finish();
  snapshots->reader.reset();
}
#endif // WOLVRIX_GRHSIM_SNAPSHOT

GsimSim::GsimSim() : dut(new SSimTop) {}

GsimSim::~GsimSim() {
  delete dut;
}

void GsimSim::single_cycle(const std::function<void()> &memory_tick, const std::function<bool()> &should_dump,
                           const std::function<bool()> &should_dump_full) {
  const bool dump = should_dump();
  const bool full = dump && should_dump_full();
  memory_tick();
  dut->step(dump, full);
  step_uart();
}

void GsimSim::reset_cycle(bool dump) {
  set_reset(1);
  dut->step(dump, dump);
  set_reset(0);
}

void GsimSim::waveform_init(uint64_t cycles) {
  waveform_init(cycles, create_noop_filename(".fst"));
}

void GsimSim::waveform_init(uint64_t cycles, const char *filename) {
#if WOLVRIX_GRHSIM_WAVEFORM
  dut->waveform_init(cycles, filename);
#else
  report_waveform_error();
#endif
}
