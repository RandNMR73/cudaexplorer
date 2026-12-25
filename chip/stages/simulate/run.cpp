// Runs a testbench that Verilator built until it says $finish, and records every signal. It knows no design.
//
//   sim SIGNALS.vcd ENDED.json SECONDS BYTES       at most so long, and at most so much of a recording (the run goes on without it)
//
// On standard output: what the testbench prints. A line that starts with \x1f is from here: "\x1f@TIME" before text printed at another time than the last, and
// "\x1f!TIME file:line" where a check failed.
#include <chrono>
#include <cstdarg>
#include <cstdio>
#include <cstdlib>
#include <memory>
#include "verilated.h"
#include "verilated_vcd_c.h"
#include "Vtop.h"

static uint64_t stamped = ~0ull;
static bool fresh = true;                          // at the start of a line, the only place for a stamp

extern "C" void kx_say(const char* format, ...) {
  static char text[1 << 16];
  va_list args;
  va_start(args, format);
  int n = vsnprintf(text, sizeof text, format, args);
  va_end(args);
  if (n <= 0) return;
  if (n >= int(sizeof text)) n = sizeof text - 1;
  uint64_t now = Verilated::threadContextp()->time();
  if (fresh && now != stamped) { printf("\x1f@%llu\n", (unsigned long long)now); stamped = now; }
  fwrite(text, 1, n, stdout);
  fresh = text[n - 1] == '\n';
}

// $error, a failed assert, $fatal and $stop come here. `maybe` is false for those that end a run whatever the limit on errors is.
void vl_stop_maybe(const char* file, int line, const char*, bool maybe) {
  auto* c = Verilated::threadContextp();
  c->errorCountInc();
  if (!fresh) { printf("\n"); fresh = true; }
  printf("\x1f!%llu %s:%d\n", (unsigned long long)c->time(), file, line);
  if (!maybe || c->errorCount() >= c->errorLimit()) { c->gotError(true); c->gotFinish(true); }
}

struct Capped : VerilatedVcdFile {
  uint64_t most, size = 0;
  explicit Capped(uint64_t m) : most(m) {}
  ssize_t write(const char* at, ssize_t n) override { size += n; return VerilatedVcdFile::write(at, n); }
};

int main(int argc, char** argv) {
  if (argc != 5) { fprintf(stderr, "usage: SIGNALS ENDED SECONDS BYTES\n"); return 2; }
  auto context = std::make_unique<VerilatedContext>();
  Verilated::threadContextp(context.get());
  context->traceEverOn(true);
  context->errorLimit(50);
  auto top = std::make_unique<Vtop>(context.get(), "");
  Capped file(strtoull(argv[4], nullptr, 10));
  VerilatedVcdC trace(&file);
  top->trace(&trace, 99);
  trace.open(argv[1]);
  auto began = std::chrono::steady_clock::now();
  const double seconds = atof(argv[3]);
  const char* why = "finish";
  bool whole = true;
  uint64_t last = 0;
  for (uint64_t n = 0;; n++) {
    top->eval();
    if (whole && file.size > file.most) whole = false;
    if (whole) { trace.dump(context->time()); last = context->time(); }
    if (context->gotFinish()) break;
    if (!top->eventsPending()) { why = "idle"; break; }
    if (n % 256 == 0 && std::chrono::duration<double>(std::chrono::steady_clock::now() - began).count() > seconds) { why = "time"; break; }
    context->time(top->nextTimeSlot());
  }
  top->final();
  trace.close();
  FILE* out = fopen(argv[2], "w");
  if (!out) return 3;
  fprintf(out, "{\"why\":\"%s\",\"error\":%s,\"errors\":%d,\"time\":%llu,\"whole\":%s,\"recorded\":%llu,\"unit\":\"%s\"}\n", why, context->gotError() ? "true" : "false",
          context->errorCount(), (unsigned long long)context->time(), whole ? "true" : "false", (unsigned long long)last, context->timeprecisionString());
  fclose(out);
  return 0;
}
