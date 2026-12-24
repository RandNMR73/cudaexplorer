// Runs any design built by Verilator and writes down the signals it is asked for. It knows no design: the build defines CLK, RST, RST_ON
// and DONE, and a plain text file says what to load, watch and dump (build.py writes it).
//
//   load PATH FILE            fill a memory in the design with 32-bit words before the reset
//   dump PATH FILE            write it out after the end
//   watch ID PATH             record this signal for the whole run; `window ID PATH` only between `from` and `to`
//   from N, to N, max N, reset N, after N
//
// A PATH is TOP.instance.signal, with [n] at the end for one element of an array. The record is 12-byte entries {cycle, id | word << 16,
// value}, one for each 32-bit word that changed, in order.
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <memory>
#include <sstream>
#include <string>
#include <vector>
#include "verilated.h"
#include "verilated_syms.h"
#include "Vtop.h"

double sc_time_stamp() { return 0; }

struct Var { uint8_t* at = nullptr; uint32_t bits = 0, stride = 0; size_t size = 0; };
struct Watch { uint32_t id; Var v; bool window; std::vector<uint32_t> last; };

static bool find(const std::string& full, Var& out) {
  std::string path = full;
  long index = -1;
  auto look = [&](const std::string& p) -> VerilatedVar* {
    size_t dot = p.rfind('.');
    if (dot == std::string::npos) return nullptr;
    const VerilatedScope* s = Verilated::threadContextp()->scopeFind(("TOP." + p.substr(0, dot)).c_str());
    return s ? s->varFind(p.substr(dot + 1).c_str()) : nullptr;
  };
  VerilatedVar* v = look(path);
  if (!v && path.back() == ']') {
    size_t b = path.rfind('[');
    index = atol(path.c_str() + b + 1);
    v = look(path.substr(0, b));
  }
  if (!v || index >= 0 && size_t(index) >= v->totalSize() / v->entSize()) return false;
  out.at = static_cast<uint8_t*>(v->datap()) + (index > 0 ? index * v->entSize() : 0);
  out.bits = v->entBits();
  out.stride = v->entSize();
  out.size = index >= 0 ? v->entSize() : v->totalSize();
  return true;
}

int main(int argc, char** argv) {
  auto context = std::make_unique<VerilatedContext>();
  Verilated::threadContextp(context.get());
  context->commandArgs(argc, argv);
  if (argc < 3) { fprintf(stderr, "usage: PLAN RECORD\n"); return 2; }
  auto top = std::make_unique<Vtop>(context.get());
  std::ifstream plan(argv[1]);
  std::vector<Watch> watches;
  std::vector<std::pair<Var, std::string>> dumps, loads;
  std::string line, missing;
  uint64_t from = 0, to = 0, most = 1000000, reset = 4, after = 0;
  top->CLK = 0;
  top->RST = RST_ON;
  top->eval();
  while (std::getline(plan, line)) {
    std::istringstream in(line);
    std::string verb, path, file;
    in >> verb;
    if (verb == "from") in >> from;
    else if (verb == "to") in >> to;
    else if (verb == "max") in >> most;
    else if (verb == "reset") in >> reset;
    else if (verb == "after") in >> after;
    else if (verb == "watch" || verb == "window") {
      Watch w{0, {}, verb == "window", {}};
      in >> w.id >> path;
      if (!find(path, w.v) || w.v.size != w.v.stride) { missing += (missing.empty() ? "" : ",") + ("\"" + path + "\""); continue; }
      w.last.assign((w.v.bits + 31) / 32, 0);
      watches.push_back(w);
    } else if (verb == "load" || verb == "dump") {
      in >> path;
      std::getline(in >> std::ws, file);
      Var v;
      if (!find(path, v)) { missing += (missing.empty() ? "" : ",") + ("\"" + path + "\""); continue; }
      (verb == "load" ? loads : dumps).push_back({v, file});
    }
  }
  if (!missing.empty()) { printf("{\"missing\":[%s]}\n", missing.c_str()); return 0; }
  for (auto& [v, file] : loads) {
    std::ifstream f(file, std::ios::binary);
    std::vector<char> data((std::istreambuf_iterator<char>(f)), {});
    if (!f.is_open() || data.size() > v.size) { printf("{\"error\":\"%s does not fit the memory it is for\"}\n", file.c_str()); return 0; }
    if (!data.empty()) memcpy(v.at, data.data(), data.size());
  }
  FILE* out = fopen(argv[2], "wb");
  if (!out) { printf("{\"error\":\"can't write the record\"}\n"); return 0; }
  static char buffer[1 << 20];
  setvbuf(out, buffer, _IOFBF, sizeof buffer);
  auto began = std::chrono::steady_clock::now();
  auto tick = [&] { top->CLK = 0; top->eval(); top->CLK = 1; top->eval(); context->timeInc(1); };
  for (uint64_t i = 0; i < reset; i++) tick();
  top->CLK = 0;
  top->RST = !RST_ON;
  top->eval();
  uint64_t n = 0, entries = 0;
  bool done = false, first = true;
  for (; n < most && entries < 40000000 && !context->gotFinish(); n++) {
    top->CLK = 0;
    top->eval();
    for (auto& w : watches) {
      bool fresh = first;
      if (w.window) {
        if (n < from || n >= to) continue;
        fresh = n == from;
      }
      for (size_t i = 0; i < w.last.size(); i++) {
        uint32_t now = 0;
        memcpy(&now, w.v.at + 4 * i, w.v.stride < 4 ? w.v.stride : 4);
        if (fresh || now != w.last[i]) {
          uint32_t e[3] = {uint32_t(n), uint32_t(w.id | i << 16), now};
          fwrite(e, 4, 3, out);
          entries++;
          w.last[i] = now;
        }
      }
    }
    first = false;
    if (top->DONE) { done = true; break; }
    top->CLK = 1;
    top->eval();
    context->timeInc(1);
  }
  double seconds = std::chrono::duration<double>(std::chrono::steady_clock::now() - began).count();
  for (uint64_t i = 0; done && i < after; i++) tick();
  bool wrote = !ferror(out);
  wrote = !fclose(out) && wrote;
  for (auto& [v, file] : dumps) {
    std::ofstream f(file, std::ios::binary);
    f.write(reinterpret_cast<char*>(v.at), v.size);
    wrote = wrote && f.good();
  }
  printf("{\"cycles\":%llu,\"done\":%s,\"entries\":%llu,\"seconds\":%.4f,\"wrote\":%s,\"bits\":{", (unsigned long long)n, done ? "true" : "false",
         (unsigned long long)entries, seconds, wrote ? "true" : "false");
  for (size_t i = 0; i < watches.size(); i++) printf("%s\"%u\":%u", i ? "," : "", watches[i].id, watches[i].v.bits);
  printf("}}\n");
  top->final();
  return 0;
}
