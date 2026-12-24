// Runs one AMD kernel in rocjitsu, AMD's emulator, and prints what happened as JSON. amd/amdemu.py writes the job and reads the answer.
// It counts what the kernel did: executions, lanes, bytes. It has no idea how long anything takes, and neither does rocjitsu.
//
// The job is a text file, one thing a line:
//   config PATH            the chip, as rocjitsu's own JSON
//   object PATH            the linked code object
//   kernel NAME
//   grid X Y Z / group X Y Z / dims N
//   segments PRIVATE GROUP bytes a work-item and bytes a group
//   kernarg ADDRESS
//   load ADDRESS PATH      put a file in the card's memory
//   save ADDRESS SIZE PATH write it back out afterwards
//   buffer ADDRESS SIZE    memory the kernel may use; anything else it touches is reported
//   limit N                stop after this many instructions, over all waves
#include "embedded_schema.h"
#include "rocjitsu/code/executable.h"
#include "rocjitsu/config/config_loader.h"
#include "rocjitsu/isa/instruction.h"
#include "rocjitsu/vm/amdgpu/aql/aql_packet_types.h"
#include "rocjitsu/vm/amdgpu/command_processor.h"
#include "rocjitsu/vm/amdgpu/cu/compute_unit.h"
#include "rocjitsu/vm/amdgpu/cu/wavefront.h"
#include "rocjitsu/vm/amdgpu/gpu_memory.h"
#include "rocjitsu/vm/plugins/execution_plugin_group.h"
#include "rocjitsu/vm/soc.h"
#include "simdojo/sim/simulation.h"
#include "util/diagnostic.h"
#ifndef HSA_LARGE_MODEL
#define HSA_LARGE_MODEL 1
#endif
#include "hsa/hsa.h"
#include "hsa/amd_hsa_queue.h"

#include <bit>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <iterator>
#include <map>
#include <memory>
#include <sstream>
#include <string>
#include <unistd.h>
#include <unordered_map>
#include <unordered_set>
#include <vector>

using namespace rocjitsu;

namespace {

constexpr uint64_t kObject = 0x10000000, kRing = 0xF0000000, kQueue = 0xF0010000, kDoorbell = 0xF0018000, kSignal = 0xF0020000,
                   kScratch = 0x4000000000, kLine = 128;

struct Range { uint64_t from, size; };

struct Job {
  std::string config, object, kernel;
  uint32_t grid[3] = {1, 1, 1}, group[3] = {1, 1, 1}, dims = 1, private_bytes = 0, group_bytes = 0;
  uint64_t kernarg = 0, limit = 50'000'000;
  std::vector<std::pair<uint64_t, std::string>> load;
  struct Save { uint64_t at, size; std::string path; };
  std::vector<Save> save;
  std::vector<Range> buffers;
};

[[noreturn]] void fail(const std::string &why) {
  std::string out;
  for (char c : why) out += c == '"' || c == '\\' ? std::string("\\") + c : c < ' ' ? std::string(" ") : std::string(1, c);
  std::printf("{\"ok\": false, \"why\": \"%s\"}\n", out.c_str());
  std::fflush(stdout);
  _exit(1);
}

std::vector<uint8_t> bytes(const std::string &path) {
  std::ifstream f(path, std::ios::binary);
  if (!f) fail("can't read " + path);
  return {std::istreambuf_iterator<char>(f), {}};
}

Job read(const char *path) {
  std::ifstream f(path);
  if (!f) fail("no job file");
  Job j;
  for (std::string line, word; std::getline(f, line);) {
    std::istringstream in(line);
    if (!(in >> word)) continue;
    auto rest = [&] { std::string s; std::getline(in >> std::ws, s); return s; };
    if (word == "config") j.config = rest();
    else if (word == "object") j.object = rest();
    else if (word == "kernel") j.kernel = rest();
    else if (word == "grid") in >> j.grid[0] >> j.grid[1] >> j.grid[2];
    else if (word == "group") in >> j.group[0] >> j.group[1] >> j.group[2];
    else if (word == "dims") in >> j.dims;
    else if (word == "segments") in >> j.private_bytes >> j.group_bytes;
    else if (word == "kernarg") in >> j.kernarg;
    else if (word == "limit") in >> j.limit;
    else if (word == "load") { uint64_t at; in >> at; j.load.emplace_back(at, rest()); }
    else if (word == "save") { uint64_t at, n; in >> at >> n; j.save.push_back({at, n, rest()}); }
    else if (word == "buffer") { Range r; in >> r.from >> r.size; j.buffers.push_back(r); }
    else fail("the job has an unknown word: " + word);
    if (in.fail() && !in.eof()) fail("the job has a bad line: " + line);
  }
  return j;
}

struct At {                      // one instruction, over the whole run
  uint64_t runs = 0, lanes = 0;  // times a wave executed it; lanes switched on, summed
  uint64_t moves = 0, moved_lanes = 0, bytes = 0, lines = 0, fresh = 0;     // memory: accesses, lanes, bytes, 128-byte lines, lines seen first here
  char space = 0;                // g global, s scalar, l local, m mixed
  bool store = false, atomic = false;
};

struct Wave { uint32_t group; uint64_t runs = 0; };

class Counter final : public ExecutionPlugin {
public:
  explicit Counter(const Job &job) : ExecutionPlugin("kernel-explorer"), job_(job) {}
  bool requires_serial_hot_hooks() const override { return true; }
  bool observes_after_execute_instruction() const override { return false; }
  bool observes_vgpr_reads() const override { return false; }
  bool observes_vgpr_writes() const override { return false; }
  bool observes_scalar_register_writes() const override { return false; }
  bool observes_sgpr_reads() const override { return false; }
  bool observes_memory_routing() const override { return true; }

  void onAmdgpuDispatchPacketProcessed(const KernelDispatchInfo &i) override {
    entry = i.code_entry_pc; wave_size = i.wave_size; vgprs = i.vgprs_per_wf; sgprs = i.sgprs_per_wf; groups = i.workgroup_count; per_group = i.wfs_per_workgroup;
  }
  void onAmdgpuBeforeExecuteInstruction(uint64_t pc, const Instruction &, amdgpu::Wavefront &wf) override {
    At &a = at[pc - entry];
    a.runs++;
    a.lanes += std::popcount(wf.exec());
    live_[&wf].runs++;
    if (++total > job_.limit) { stopped = true; print(); _exit(0); }
  }
  void onAmdgpuMemoryAccessRouted(const amdgpu::MemoryAccessObservation &m, const Instruction &, amdgpu::Wavefront &) override {
    At &a = at[m.pc - entry];
    a.moves++;
    a.store |= !m.is_load;
    a.atomic |= m.atomic_op != decltype(m.atomic_op){};
    const char s = m.route == amdgpu::MemoryRoute::GLOBAL ? 'g' : m.route == amdgpu::MemoryRoute::SCALAR ? 's' : m.route == amdgpu::MemoryRoute::LOCAL ? 'l' : 'o';
    a.space = a.space && a.space != s ? 'm' : s;
    const uint64_t each = m.bytes_per_lane();
    auto one = [&](uint64_t from, uint64_t lane) {
      a.bytes += each;
      a.moved_lanes++;
      if (s != 'g' && s != 's') return;
      for (uint64_t l = from / kLine; l <= (from + (each ? each - 1 : 0)) / kLine; l++)
        if (now_.insert(l).second) { a.lines++; a.fresh += seen_.insert(l).second; }
      if (!allowed(from, each, m.is_load)) stray(m.pc - entry, from, each, lane, !m.is_load);
    };
    now_.clear();
    if (s == 's') { if (!m.addresses.empty()) one(m.addresses[0], 0); return; }
    const uint64_t lanes = m.request_lane_mask;
    for (size_t i = 0; i < m.addresses.size() && i < 64; i++)
      if (lanes >> i & 1 && !(m.scratch_lane_mask >> i & 1)) one(m.addresses[i], i);
    for (size_t i = 0; i < m.secondary_addresses.size() && i < 64; i++)
      if (lanes >> i & 1) one(m.secondary_addresses[i], i);
  }
  void onAmdgpuWavefrontDispatched(amdgpu::Wavefront &wf) override { live_[&wf] = {wf.wg_id()}; }
  void onAmdgpuWavefrontHalted(amdgpu::Wavefront &wf) override { end(wf); }
  void onAmdgpuWavefrontCancelled(amdgpu::Wavefront &wf) override {
    if (problem.empty()) {
      const char *more = wf.instruction_execution_error_detail();
      problem = "The emulator stopped a wave at " + std::string(wf.instruction_execution_error_mnemonic()) + " (reason " +
                std::to_string(static_cast<int>(wf.instruction_execution_error())) + (more ? std::string(": ") + more : "") + ")";
      problem_at = wf.pc - entry;
    }
    end(wf);
  }
  void onAmdgpuBarrierResolved(std::span<amdgpu::Wavefront *>, BarrierKind) override { barriers++; }

  void print() {
    std::string out = "{\"ok\": " + std::string(problem.empty() && !stopped ? "true" : "false") + ", \"stopped\": " + (stopped ? "true" : "false");
    auto num = [&](const char *k, uint64_t v) { out += std::string(", \"") + k + "\": " + std::to_string(v); };
    num("instructions", total); num("wave_size", wave_size); num("vgprs", vgprs); num("sgprs", sgprs); num("groups", groups); num("waves_per_group", per_group);
    num("barriers", barriers); num("lines_touched", seen_.size()); num("strays", strays);
    if (!problem.empty()) {
      std::string clean;
      for (char c : problem) clean += c == '"' || c == '\\' ? '\'' : c;
      out += ", \"problem\": \"" + clean + "\""; num("problem_at", problem_at);
    }
    out += ", \"at\": {";
    bool first = true;
    for (auto &[pc, a] : at) {
      out += (first ? "\"" : ", \"") + std::to_string(pc) + "\": [" + std::to_string(a.runs) + ", " + std::to_string(a.lanes) + ", " + std::to_string(a.moves) + ", " +
             std::to_string(a.moved_lanes) + ", " + std::to_string(a.bytes) + ", " + std::to_string(a.lines) + ", " + std::to_string(a.fresh) + ", \"" +
             (a.space ? std::string(1, a.space) : "") + (a.atomic ? "a" : a.store ? "w" : "") + "\"]";
      first = false;
    }
    out += "}, \"waves\": [";
    for (size_t i = 0; i < done_.size(); i++) out += (i ? ", [" : "[") + std::to_string(done_[i].group) + ", " + std::to_string(done_[i].runs) + "]";
    out += "], \"stray\": [" + stray_text_ + "]}";
    std::puts(out.c_str());
    std::fflush(stdout);
  }

  std::map<uint64_t, At> at;
  uint64_t entry = 0, total = 0, barriers = 0, strays = 0, problem_at = 0;
  uint32_t wave_size = 0, vgprs = 0, sgprs = 0, groups = 0, per_group = 0;
  bool stopped = false;
  std::string problem;

private:
  bool allowed(uint64_t from, uint64_t size, bool load) const {
    if (load && from >= kRing && from + size <= kRing + sizeof(hsa_kernel_dispatch_packet_t)) return true;      // the packet that started it: the grid's size is there
    for (const Range &r : job_.buffers)
      if (from >= r.from && from + size <= r.from + r.size) return true;
    return false;
  }
  void stray(uint64_t pc, uint64_t at_, uint64_t size, uint64_t lane, bool store) {
    if (strays++ >= 20) return;
    stray_text_ += (stray_text_.empty() ? "[" : ", [") + std::to_string(pc) + ", " + std::to_string(at_) + ", " + std::to_string(size) + ", " + std::to_string(lane) + ", " + (store ? "true" : "false") + "]";
  }
  void end(amdgpu::Wavefront &wf) {
    if (auto it = live_.find(&wf); it != live_.end()) { done_.push_back(it->second); live_.erase(it); }
  }
  const Job &job_;
  std::unordered_map<const amdgpu::Wavefront *, Wave> live_;
  std::vector<Wave> done_;
  std::unordered_set<uint64_t> seen_, now_;
  std::string stray_text_;
};

} // namespace

int main(int argc, char **argv) {
  if (argc != 2) fail("usage: kxrun JOB");
  Job job = read(argv[1]);
  util::StringDiagnostic said;
  auto got = config::load_config(job.config, kEmbeddedSchema, said.emitter(), 1);
  if (got.failed()) fail("the chip's description: " + said.message());
  config::LoadedConfig loaded = std::move(got).value();
  SoC *soc = loaded.soc();
  amdgpu::GpuMemory *memory = loaded.memory();
  const auto target = loaded.target;
  simdojo::SimulationEngine engine(loaded.engine_config);
  engine.topology().set_root(loaded.take_root());
  if (loaded.wire_links(engine.topology(), said.emitter()).failed() || engine.create(said.emitter()).failed()) fail("the chip's wiring: " + said.message());

  Executable object(job.object);
  AmdGpuCodeObject *code = object.is_valid() ? object.code_object(target, 0) : nullptr;
  if (!code) fail("the code object isn't one for this chip");
  if (!code->load_to_memory(memory, kObject)) fail("the code object doesn't fit in memory");
  const uint64_t descriptor = code->kernel_descriptor_offset(job.kernel);
  if (!descriptor) fail("there is no kernel called " + job.kernel);
  job.buffers.push_back({kObject, code->mem_size()});
  for (auto &[at, path] : job.load) {
    auto data = bytes(path);
    if (!data.empty()) memory->load_image(data.data(), data.size(), at);
  }

  auto counter = std::make_unique<Counter>(job);
  Counter &count = *counter;
  auto plugins = std::make_shared<ExecutionPluginGroup>(PluginSinkConfig{});
  if (!plugins->add(std::move(counter))) fail("the counter wasn't taken");
  soc->set_plugin_group(plugins);

  // The queue's record, as ROCm's runtime would leave it. Kernels read the launch packet through it, and scratch memory is described in it.
  // Without scratch memory of its own rocjitsu puts it at 4 GB, where the buffers are.
  amd_queue_v2_t record{};
  if (job.private_bytes) {
    const auto isa = isa_properties(soc->arch());
    const uint64_t each = (uint64_t{job.private_bytes} * 64 + isa.compute_tmpring_wavesize_granule - 1) / isa.compute_tmpring_wavesize_granule;
    if (each >= 1ull << isa.compute_tmpring_wavesize_bits) fail("the kernel needs more scratch memory than the card can give a wave");
    record.compute_tmpring_size = 4032u | static_cast<uint32_t>(each) << 12;      // the field holds up to 4,095 waves and must divide by the shader engines
    record.scratch_backing_memory_location = kScratch;
    record.scratch_wave64_lane_byte_size = static_cast<uint32_t>(each * isa.compute_tmpring_wavesize_granule / 64);
    record.scratch_resource_descriptor[0] = static_cast<uint32_t>(kScratch);
    record.scratch_resource_descriptor[1] = static_cast<uint32_t>(kScratch >> 32) | 1u << 31;      // interleaved
    record.scratch_resource_descriptor[2] = 0xffffffff;
    record.scratch_resource_descriptor[3] = 1u << 23 | 3u << 21 | 1u << 19;       // by lane, 64 of them, 4 bytes at a time: what LLVM uses on CDNA
  }
  record.write_dispatch_id = 1;
  record.group_segment_aperture_base_hi = 1u << 16;
  record.private_segment_aperture_base_hi = 2u << 16;
  memory->load_image(reinterpret_cast<const uint8_t *>(&record), sizeof(record), kQueue);
  memory->write64(kDoorbell, 0);
  // Where a general pointer means local memory and where a lane's own: the addresses Linux's driver uses.
  constexpr uint64_t kLocal = 1ull << 48, kPrivate = 2ull << 48, kWindow = 0xffffffff;
  for (amdgpu::ComputeUnitCore *cu : soc->all_cus()) cu->set_apertures(kLocal, kLocal + kWindow, kPrivate, kPrivate + kWindow);
  amdgpu::CommandProcessor *cp = soc->xcd(0)->command_processor();
  amdgpu::ComputeQueueConfig queue{};
  queue.queue_id = 1;
  queue.ring_base_va = kRing;
  queue.ring_size = 64 * amdgpu::kAqlPacketBytes;
  queue.read_ptr_va = kQueue + offsetof(amd_queue_v2_t, read_dispatch_id);
  queue.write_ptr_va = kQueue + offsetof(amd_queue_v2_t, write_dispatch_id);
  queue.doorbell_va = kDoorbell;
  queue.uses_kfd_queue_abi = true;
  queue.doorbell_mode = amdgpu::QueueDoorbellMode::VmPolled;
  cp->register_queue(std::move(queue));

  memory->write64(kSignal + 8, 1);
  hsa_kernel_dispatch_packet_t p{};
  p.header = HSA_PACKET_TYPE_KERNEL_DISPATCH;
  p.setup = job.dims;
  p.workgroup_size_x = job.group[0]; p.workgroup_size_y = job.group[1]; p.workgroup_size_z = job.group[2];
  p.grid_size_x = job.grid[0]; p.grid_size_y = job.grid[1]; p.grid_size_z = job.grid[2];
  p.private_segment_size = job.private_bytes;
  p.group_segment_size = job.group_bytes;
  p.kernel_object = kObject + descriptor;
  p.kernarg_address = reinterpret_cast<void *>(job.kernarg);
  p.completion_signal.handle = kSignal;
  memory->load_image(reinterpret_cast<const uint8_t *>(&p), sizeof(p), kRing);
  memory->write64(kDoorbell, 1);
  cp->engine()->schedule_event_now(cp->doorbell_event());
  engine.run();
  soc->flush_all();

  if (count.problem.empty() && memory->read64(kSignal + 8) != 0) {
    count.problem = "The kernel didn't finish: waves are waiting for something that never comes";
  }
  for (const auto &s : job.save) {
    std::vector<uint8_t> out(s.size);
    memory->read_block(s.at, out);
    std::ofstream(s.path, std::ios::binary).write(reinterpret_cast<const char *>(out.data()), out.size());
  }
  count.print();
  _exit(0);
}
