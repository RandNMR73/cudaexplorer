/* walk.cpp: every instruction LLVM knows for one architecture, as JSON lines. build.py compiles and runs it; nothing else does.

     walk arm64|x86_64|riscv64 cpus [NAME...]    the chips LLVM names, each with the number of the timing table it really uses
     walk arm64|x86_64|riscv64 forms I/N CPU...  one line a form, with each chip's timing: part I of N, so that several can run at once

   A form is one LLVM opcode. For each it tries operands until LLVM's encoder and decoder agree on the bits, so nothing here is
   taken from a manual or from memory. Opcodes with no such bits (LLVM's internal ones) are left out. Fields are found by
   changing one thing at a time and looking at which bits move. */
#include "llvm/MC/MCAsmBackend.h"
#include "llvm/MC/MCAsmInfo.h"
#include "llvm/MC/MCCodeEmitter.h"
#include "llvm/MC/MCContext.h"
#include "llvm/MC/MCDisassembler/MCDisassembler.h"
#include "llvm/MC/MCInst.h"
#include "llvm/MC/MCInstPrinter.h"
#include "llvm/MC/MCInstrInfo.h"
#include "llvm/MC/MCObjectFileInfo.h"
#include "llvm/MC/MCParser/MCAsmParser.h"
#include "llvm/MC/MCParser/MCTargetAsmParser.h"
#include "llvm/MC/MCRegisterInfo.h"
#include "llvm/MC/MCStreamer.h"
#include "llvm/MC/MCSubtargetInfo.h"
#include "llvm/MC/TargetRegistry.h"
#include "llvm/ADT/StringExtras.h"
#include "llvm/Support/JSON.h"
#include "llvm/Support/SourceMgr.h"
#include "llvm/Support/TargetSelect.h"
#include "llvm/Support/raw_ostream.h"
#include <cmath>
#include <map>
#include <random>
#include <set>
#include <sys/wait.h>
#include <unistd.h>
using namespace llvm;

static bool arm;                   /* whole words, whose bits can be tried one by one: ARM, and RISC-V, which rv says */
static bool rv;
static Triple tt;
static const Target *target;
static std::unique_ptr<MCRegisterInfo> mri;
static std::unique_ptr<MCAsmInfo> mai;
static std::unique_ptr<MCInstrInfo> mii;
static MCTargetOptions options;
static unsigned hwmode;            /* 64-bit pointers, in LLVM's terms */

/* Catches the instruction the parser makes instead of writing it anywhere. */
struct Catch : MCStreamer {
  std::vector<MCInst> got;
  Catch(MCContext &c) : MCStreamer(c) {}
  bool emitSymbolAttribute(MCSymbol *, MCSymbolAttr) override { return true; }
  void emitCommonSymbol(MCSymbol *, uint64_t, Align) override {}
  void emitInstruction(const MCInst &i, const MCSubtargetInfo &) override { got.push_back(i); }
};

struct Open : MCInstPrinter { static constexpr bool MCInstPrinter::*aliases = &Open::PrintAliases; };      /* protected, with no setter */

/* One chip or one set of extensions: an encoder, a decoder, a printer and a parser. */
struct Kit {
  std::unique_ptr<MCSubtargetInfo> sti;
  std::unique_ptr<MCContext> ctx;
  std::unique_ptr<MCDisassembler> dis;
  std::unique_ptr<MCCodeEmitter> enc;
  std::unique_ptr<MCInstPrinter> pr;
  Kit(StringRef cpu, bool everything) {
    sti.reset(target->createMCSubtargetInfo(tt, cpu, ""));
    if (everything) all();
    ctx = std::make_unique<MCContext>(tt, *mai, *mri, *sti);
    dis.reset(target->createMCDisassembler(*sti, *ctx));
    enc.reset(target->createMCCodeEmitter(*mii, *ctx));
    pr.reset(target->createMCInstPrinter(tt, arm ? 0 : 1, *mai, *mii, *mri));
    pr->setPrintImmHex(false);
  }
  /* RISC-V's standard extensions: LLVM describes each as "'Zba' (...)". Those of one maker, drafts, and those that give another's bits a second meaning stay out. */
  static bool standard(const SubtargetFeatureKV &f) {
    StringRef k(f.key());
    static const std::set<std::string> clash{"e", "zfinx", "zdinx", "zhinx", "zhinxmin", "zcmp", "zcmt", "zce", "zcf", "zclsd", "zilsd"};
    return StringRef(f.desc()).starts_with("'") && !k.starts_with("x") && !k.starts_with("experimental") && !k.starts_with("zvl") && !clash.count(k.str());
  }
  void all() {
    if (rv) { for (auto &f : sti->getAllProcessorFeatures()) if (standard(f) && !sti->checkFeatures(("+" + StringRef(f.key())).str())) sti->ApplyFeatureFlag(("+" + StringRef(f.key())).str()); return; }
    if (arm) { sti->ApplyFeatureFlag("+all"); return; }
    for (auto &f : sti->getAllProcessorFeatures()) {
      StringRef k(f.key());
      if (!k.ends_with("bit-mode") && !k.starts_with("prefer") && !k.starts_with("tuning") && k != "soft-float" && !sti->checkFeatures(("+" + k).str())) sti->ApplyFeatureFlag(("+" + k).str());
    }
  }
  bool encode(const MCInst &i, SmallVectorImpl<char> &out) {
    SmallVector<MCFixup, 4> fix;
    enc->encodeInstruction(i, out, fix, *sti);
    return !arm || fix.empty();        /* on x86 a jump's distance is always left for the linker, as zeros */
  }
  bool decode(ArrayRef<uint8_t> b, MCInst &i) {
    uint64_t size = 0;
    i.clear();
    return dis->getInstruction(i, size, b, 0, nulls()) == MCDisassembler::Success && size == b.size();
  }
  std::string text(const MCInst &i, bool alias = true) {
    std::string s;
    raw_string_ostream o(s);
    pr.get()->*Open::aliases = alias;
    pr->printInst(&i, 0, "", *sti, o);
    std::string clean;
    for (char c : StringRef(o.str()).split('\n').first.trim()) clean += c == '\t' ? ' ' : c;
    return clean;
  }
};

/* What the assembler makes of a line under some extensions, or why it refuses. */
static bool assemble(const MCSubtargetInfo &sti, StringRef line, MCInst &out, std::string *why = nullptr) {
  SourceMgr sm;
  sm.AddNewSourceBuffer(MemoryBuffer::getMemBufferCopy((line + "\n").str()), SMLoc());
  std::string said;
  sm.setDiagHandler([](const SMDiagnostic &d, void *p) { auto &s = *(std::string *)p; if (s.empty()) s = d.getMessage().str(); }, &said);
  MCContext ctx(tt, *mai, *mri, sti, &sm);
  std::unique_ptr<MCObjectFileInfo> mofi(target->createMCObjectFileInfo(ctx, false));
  ctx.setObjectFileInfo(mofi.get());
  Catch st(ctx);
  target->createNullTargetStreamer(st);
  std::unique_ptr<MCAsmParser> p(createMCAsmParser(sm, ctx, st, *mai));
  std::unique_ptr<MCTargetAsmParser> tp(target->createMCAsmParser(sti, *p, *mii));
  if (!arm) p->setAssemblerDialect(1), p->setParsingMSInlineAsm(false);
  p->setTargetParser(*tp);
  bool bad = p->Run(false);
  if (why) *why = said;
  if (bad || st.got.size() != 1) return false;
  out = st.got[0];
  return true;
}

static std::string hex(ArrayRef<char> b) { return toHex(ArrayRef<uint8_t>((const uint8_t *)b.data(), b.size()), true); }
static ArrayRef<uint8_t> raw(ArrayRef<char> b) { return {(const uint8_t *)b.data(), b.size()}; }

struct Timed { std::string name; std::unique_ptr<Kit> kit; };

static int regclass(const MCInstrDesc &d, unsigned n) { return (arm && !rv) || !d.operands()[n].isLookupRegClassByHwMode() ? d.operands()[n].RegClass : mii->getOpRegClassID(d.operands()[n], hwmode); }

/* AH, BH, CH and DH can't be used beside a REX prefix, and LLVM stops the program rather than say so. */
static bool high(MCRegister r) { StringRef n(mri->getName(r)); return !arm && n.size() == 2 && n[1] == 'H' && StringRef("ABCD").contains(n[0]); }

/* One try at operands. Try 0 has small distinct registers and plain numbers; later ones are random. */
static MCInst guess(const MCInstrDesc &d, unsigned turn, std::mt19937 &rng) {
  static const int64_t plain[] = {1, 0, 2, 3, 4, 8, 16, 5, 7, 15, 31, 63, 32, 64, 12, 24, 48, 128, 255, 256, 127, -1, -2, -8, -16, 1024, 4095, 4096, 0x1000, 61440, 0x3f, 0xf0f, 112, 11, 13};
  MCInst i;
  i.setOpcode(d.getOpcode());
  unsigned mem = 0, regs = 0;
  bool wild = turn >= 40;
  auto pick = [&](unsigned n) { return rng() % n; };
  for (unsigned n = 0; n < d.getNumOperands(); n++) {
    auto &o = d.operands()[n];
    int tied = d.getOperandConstraint(n, MCOI::TIED_TO);
    if (tied >= 0 && (unsigned)tied < i.getNumOperands()) { i.addOperand(i.getOperand(tied)); continue; }
    int rc = regclass(d, n);
    bool memory = !arm && o.OperandType == MCOI::OPERAND_MEMORY;
    if (memory) {       /* base, scale, index, displacement, segment */
      unsigned part = mem++ % 5;
      if (part == 1) { i.addOperand(MCOperand::createImm(wild ? 1 << pick(4) : 1)); continue; }
      if (part == 3) { i.addOperand(MCOperand::createImm(wild ? (int)pick(200) - 100 : 0)); continue; }
      if (part == 4) { i.addOperand(MCOperand::createReg(0)); continue; }
      if (rc >= 0) {
        auto &c = mri->getRegClass(rc);
        bool gpr = c.contains(mri->getProgramCounter()) || StringRef(mri->getRegClassName(&c)).starts_with("GR");
        if (part == 2 && gpr && !wild) { i.addOperand(MCOperand::createReg(0)); continue; }
        unsigned want = part ? 1 : 6;               /* [rsi], and xmm1 for a vector of indexes */
        for (unsigned k = 0; k < c.getNumRegs(); k++) {
          unsigned r = c.getRegister(wild ? pick(c.getNumRegs()) : k);
          StringRef nm(mri->getName(r));
          if (r == mri->getProgramCounter() || nm == "RIP" || nm == "EIP" || nm == "RIZ" || nm == "EIZ" || nm == "RSP") continue;
          if (wild || (gpr ? nm == "RSI" : nm.ends_with(std::to_string(want)))) { i.addOperand(MCOperand::createReg(r)); break; }
        }
        if (i.getNumOperands() == n) i.addOperand(MCOperand::createReg(c.getRegister(0)));
        continue;
      }
    }
    if (rv && rc >= 0 && turn % 2 == 0 && StringRef(mri->getRegClassName(&mri->getRegClass(rc))) == "VMV0") { i.addOperand(MCOperand::createReg(0)); continue; }     /* no mask */
    if (rc >= 0) {
      auto &c = mri->getRegClass(rc);
      unsigned k = wild ? pick(c.getNumRegs()) : std::min(regs, c.getNumRegs() - 1);
      if (!wild && !arm && StringRef(mri->getRegClassName(&c)).contains("WM")) k = 1;    /* k0 means no mask */
      if (!wild) for (unsigned at = k; at < c.getNumRegs(); at++) {        /* none shared with an earlier operand */
        bool clash = false;
        for (unsigned m = 0; m < i.getNumOperands(); m++) if (i.getOperand(m).isReg() && i.getOperand(m).getReg()) clash |= mri->regsOverlap(i.getOperand(m).getReg(), c.getRegister(at));
        if (!clash && !high(c.getRegister(at))) { k = at; break; }
      }
      regs++;
      while (high(c.getRegister(k))) k = wild ? pick(c.getNumRegs()) : 0;
      i.addOperand(MCOperand::createReg(c.getRegister(k)));
      continue;
    }
    if (rv && !turn && mii->getName(d.getOpcode()).starts_with("F") && !d.mayLoad() && !d.mayStore()) { i.addOperand(MCOperand::createImm(7)); continue; }     /* the rounding that is set, which isn't written */
    unsigned m = std::size(plain), at = n - regs;
    i.addOperand(MCOperand::createImm(turn < m ? plain[turn] : turn < 40 ? plain[(turn * 7 + at * 5) % m] : pick(3) ? plain[pick(m)] : (int64_t)(pick(2) ? pick(65536) : pick(64))));
  }
  return i;
}

static json::Array names(ArrayRef<MCPhysReg> r) {
  json::Array a;
  for (auto x : r) a.push_back(mri->getName(x));
  return a;
}

static void form(unsigned op, Kit &all, std::vector<Timed> &chips, raw_ostream &out) {
  const MCInstrDesc &d = mii->get(op);
  if (d.isPseudo()) return;
  std::mt19937 rng(op);
  std::map<std::string, MCInst> seen;           /* bits -> what they decode to */
  std::vector<std::string> order;
  MCInst got;
  for (unsigned t = 0; t < 900 && seen.size() < 40; t++) {
    MCInst i = guess(d, t, rng);
    SmallVector<char, 16> b;
    if (!all.encode(i, b) || b.empty() || (arm && b.size() != 4 && !(rv && b.size() == 2))) continue;
    if (!all.decode(raw(b), got) || got.getOpcode() != op) continue;
    std::string key(b.begin(), b.end());
    if (seen.emplace(key, got).second) order.push_back(key);
  }
  if (order.empty()) return;
  /* the example: the first whose text assembles back to the same bits */
  std::string best;
  MCInst back;
  std::string becomes;
  for (auto &k : order) {
    std::string s = all.text(seen[k]);
    if (s.empty() || !assemble(*all.sti, s, back)) continue;
    SmallVector<char, 16> b;
    all.encode(back, b);
    if (std::string(b.begin(), b.end()) == k) { best = k; break; }
    if (becomes.empty() && back.getOpcode() != op) becomes = mii->getName(back.getOpcode()).str();
  }
  bool exact = !best.empty();
  if (!exact) best = order[0];
  const MCInst &ex = seen[best];
  json::Object o{{"op", mii->getName(op)}, {"text", all.text(ex)}, {"plain", all.text(ex, false)}, {"hex", hex(ArrayRef<char>(best.data(), best.size()))}, {"exact", exact}};
  if (!exact && !becomes.empty()) o["becomes"] = becomes;

  /* fields: which bits move when one operand does */
  unsigned bits = best.size() * 8;
  std::vector<std::set<unsigned>> moved(ex.getNumOperands());
  if (arm) {
    uint32_t keep = 0, value = 0;
    memcpy(&value, best.data(), best.size());
    for (auto &k : order)
      for (unsigned bit = 0; bit < k.size() * 8; bit++) {
        std::string f = k;
        f[bit / 8] ^= 1 << bit % 8;
        if (!all.decode(raw(ArrayRef<char>(f.data(), f.size())), got) || got.getOpcode() != op) continue;
        keep |= 1u << bit;
        const MCInst &from = seen[k];
        for (unsigned n = 0; n < from.getNumOperands() && n < got.getNumOperands(); n++) {
          const MCOperand &x = from.getOperand(n), &y = got.getOperand(n);
          if (x.isReg() ? !y.isReg() || x.getReg() != y.getReg() : x.isImm() && (!y.isImm() || x.getImm() != y.getImm())) moved[n].insert(bit);
        }
      }
    o["free"] = (int64_t)keep;
    o["word"] = (int64_t)value;
  } else {
    for (unsigned n = 0; n < ex.getNumOperands() && n < d.getNumOperands(); n++) {
      int rc = regclass(d, n);
      if (d.getOperandConstraint(n, MCOI::TIED_TO) >= 0) continue;
      for (unsigned t = 0; t < 40; t++) {
        MCInst i = ex;
        if (ex.getOperand(n).isReg()) {
          if (rc < 0) break;
          auto &c = mri->getRegClass(rc);
          if (t >= c.getNumRegs()) break;
          MCRegister r = c.getRegister(t);
          if (high(r)) continue;
          i.getOperand(n).setReg(r);
          for (unsigned m = 0; m < d.getNumOperands(); m++) if (d.getOperandConstraint(m, MCOI::TIED_TO) == (int)n) i.getOperand(m).setReg(r);
        } else if (ex.getOperand(n).isImm()) i.getOperand(n).setImm(t < 8 ? 1 << t : (int)t);
        SmallVector<char, 16> b;
        all.encode(i, b);
        if (b.size() != best.size() || !all.decode(raw(b), got) || got.getOpcode() != op) continue;
        for (unsigned bit = 0; bit < bits; bit++) if ((b[bit / 8] ^ best[bit / 8]) >> bit % 8 & 1) moved[n].insert(bit);
      }
    }
  }
  json::Array ops;
  for (unsigned n = 0; n < d.getNumOperands(); n++) {
    auto &p = d.operands()[n];
    int rc = regclass(d, n), tied = d.getOperandConstraint(n, MCOI::TIED_TO);
    json::Object x{{"type", (int)p.OperandType}};
    if (rc >= 0) x["class"] = mri->getRegClassName(&mri->getRegClass(rc));
    if (n < d.getNumDefs()) x["def"] = true;
    if (tied >= 0) x["tied"] = tied;
    if (n < ex.getNumOperands()) {
      auto &v = ex.getOperand(n);
      if (v.isReg() && v.getReg()) x["is"] = mri->getName(v.getReg());
      if (v.isImm()) x["is"] = v.getImm();
      json::Array b;
      for (unsigned k : moved[n]) b.push_back((int)k);
      if (!b.empty()) x["bits"] = std::move(b);
    }
    ops.push_back(std::move(x));
  }
  o["ops"] = std::move(ops);
  o["reads"] = names(d.implicit_uses());
  o["writes"] = names(d.implicit_defs());
  json::Array is;
  if (d.mayLoad()) is.push_back("load");
  if (d.mayStore()) is.push_back("store");
  if (d.hasUnmodeledSideEffects()) is.push_back("effects");
  if (d.isBranch()) is.push_back("branch");
  if (d.isConditionalBranch()) is.push_back("conditional");
  if (d.isCall()) is.push_back("call");
  if (d.isReturn()) is.push_back("return");
  if (d.isCommutable()) is.push_back("commutes");
  o["is"] = std::move(is);

  /* other spellings the printer chooses for some operands: cmp for subs, lsl for ubfm */
  if (arm) {
    std::map<std::string, std::pair<std::string, std::string>> also;
    auto head = [](const std::string &s) { return s.substr(0, s.find(' ')); };
    auto look = [&](const std::string &k, const MCInst &i) {
      std::string a = all.text(i), p = all.text(i, false);
      if (head(a) != head(p)) also.emplace(head(a), std::make_pair(a, hex(ArrayRef<char>(k.data(), k.size()))));
    };
    for (auto &k : order) {
      look(k, seen[k]);
      if (rv) for (unsigned way = 0; way < 16 && k.size() == 4; way++) {     /* x0 in each place, and an immediate of 0, 1 or -1 */
        uint32_t w; memcpy(&w, k.data(), 4);
        if (way & 1) w &= ~(31u << 7);
        if (way & 2) w &= ~(31u << 15);
        if (way >> 2 == 1) w &= ~(31u << 20);
        if (way >> 2 == 2) w = (w & 0xfffff) | 1u << 20;
        if (way >> 2 == 3) w |= 0xfffu << 20;
        std::string z((char *)&w, 4);
        if (all.decode(raw(ArrayRef<char>(z.data(), 4)), got) && got.getOpcode() == op) look(z, got);
      }
      else for (unsigned f = 0; f < 32; f += 5) {     /* each register field in turn as number 31 */
        uint32_t w; memcpy(&w, k.data(), 4);
        w |= 31u << f;
        std::string z((char *)&w, 4);
        if (all.decode(raw(ArrayRef<char>(z.data(), 4)), got) && got.getOpcode() == op) look(z, got);
      }
    }
    json::Object a;
    for (auto &[k, v] : also) a[k] = json::Array{v.first, v.second};
    if (!a.empty()) o["also"] = std::move(a);
  }

  /* extensions: what the assembler says with none, and each single one that is enough */
  if (exact) {
    static std::unique_ptr<MCSubtargetInfo> none(target->createMCSubtargetInfo(tt, rv ? "generic-rv64" : arm ? "generic" : "x86-64", ""));
    static std::vector<std::pair<std::string, std::unique_ptr<MCSubtargetInfo>>> one;
    if (one.empty()) {
      if (rv) {}
      else if (arm) { none->ApplyFeatureFlag("-neon"); none->ApplyFeatureFlag("-fp-armv8"); }
      else for (const char *f : {"-sse2", "-sse", "-x87", "-mmx", "-cmov", "-fxsr", "-cx8"}) none->ApplyFeatureFlag(f);
      for (auto &f : none->getAllProcessorFeatures()) {
        StringRef k(f.key());
        if (k.ends_with("bit-mode") || k == "all" || k == "soft-float" || (rv && !Kit::standard(f))) continue;
        std::unique_ptr<MCSubtargetInfo> s(target->createMCSubtargetInfo(tt, rv ? "generic-rv64" : arm ? "generic" : "x86-64", ""));
        s->setFeatureBits(none->getFeatureBits());
        s->ApplyFeatureFlag(("+" + k).str());
        one.emplace_back(k.str(), std::move(s));
      }
    }
    std::string s = all.text(ex), why;
    if (!assemble(*none, s, back, &why)) {
      o["needs"] = why;
      static std::map<std::string, std::vector<std::string>> known;       /* the same answer has the same cure */
      auto [at, fresh] = known.try_emplace(rv ? why + std::to_string(best.size()) : why);
      if (fresh) for (auto &[k, sti] : one) if (assemble(*sti, s, back) && back.getOpcode() == op) at->second.push_back(k);
      json::Array a;
      for (auto &k : at->second) {        /* RISC-V's extensions contain each other: v isn't worth saying where zve32x is enough */
        bool more = false;
        if (rv) for (auto &[n, x] : one) if (n == k) for (auto &j : at->second) for (auto &[m, y] : one)
          more |= m == j && j != k && x->getFeatureBits() != y->getFeatureBits() && (x->getFeatureBits() & y->getFeatureBits()) == y->getFeatureBits();
        if (!more) a.push_back(k);
      }
      o["enough"] = std::move(a);
    }
  }

  json::Object timing;
  for (auto &c : chips) {
    auto &sti = *c.kit->sti;
    const MCSchedModel &m = sti.getSchedModel();
    if (exact ? !assemble(sti, all.text(ex), back) || back.getOpcode() != op : !c.kit->decode(raw(ArrayRef<char>(best.data(), best.size())), got)) continue;
    if (!m.hasInstrSchedModel()) { timing[c.name] = nullptr; continue; }        /* it has the instruction, and LLVM no table */
    unsigned sc = d.getSchedClass();
    const MCSchedClassDesc *s = m.getSchedClassDesc(sc);
    for (int hop = 0; hop < 8 && s->isValid() && s->isVariant(); hop++) { sc = sti.resolveVariantSchedClass(sc, &ex, mii.get(), m.getProcessorID()); s = m.getSchedClassDesc(sc); }
    if (!s->isValid() || s->isVariant()) { timing[c.name] = nullptr; continue; }
    json::Array lat, ports, adv;
    for (unsigned n = 0; n < s->NumWriteLatencyEntries; n++) lat.push_back(sti.getWriteLatencyEntry(s, n)->Cycles);
    for (auto *w = sti.getWriteProcResBegin(s); w != sti.getWriteProcResEnd(s); ++w)
      if (w->ReleaseAtCycle) ports.push_back(json::Array{m.getProcResource(w->ProcResourceIdx)->Name, w->ReleaseAtCycle - w->AcquireAtCycle});
    std::set<unsigned> uses;
    for (auto &e : sti.getReadAdvanceEntries(*s)) uses.insert(e.UseIdx);
    unsigned self = s->NumWriteLatencyEntries ? sti.getWriteLatencyEntry(s, 0)->WriteResourceID : 0;
    for (unsigned u : uses) if (int c2 = sti.getReadAdvanceCycles(s, u, self)) adv.push_back(json::Array{(int)u, c2});
    double each = MCSchedModel::getReciprocalThroughput(sti, *s);
    timing[c.name] = json::Array{m.computeInstrLatency(sti, *s), std::isfinite(each) ? json::Value(each) : json::Value(nullptr), (int)s->NumMicroOps, std::move(lat), std::move(ports), std::move(adv)};
  }
  o["timing"] = std::move(timing);
  out << json::Value(std::move(o)) << "\n";
}

int main(int argc, char **argv) {
  if (argc < 3) return 2;
  rv = StringRef(argv[1]) == "riscv64";
  arm = rv || StringRef(argv[1]) == "arm64";
  InitializeAllTargetInfos(); InitializeAllTargetMCs(); InitializeAllAsmParsers(); InitializeAllDisassemblers();
  tt = Triple(rv ? "riscv64-unknown-linux-gnu" : arm ? "arm64-apple-macosx13" : "x86_64-unknown-linux-gnu");
  std::string err;
  target = TargetRegistry::lookupTarget(tt, err);
  if (!target) { errs() << err << "\n"; return 1; }
  mri.reset(target->createMCRegInfo(tt));
  mai.reset(target->createMCAsmInfo(*mri, tt, options));
  mii.reset(target->createMCInstrInfo());
  if (StringRef(argv[2]) == "cpus") {
    std::unique_ptr<MCSubtargetInfo> s(target->createMCSubtargetInfo(tt, "", ""));
    std::vector<std::string> all;
    for (auto &c : s->getAllProcessorDescriptions()) all.push_back(StringRef(c.key()).str());
    for (int i = 3; i < argc; i++) if (std::find(all.begin(), all.end(), argv[i]) == all.end()) all.push_back(argv[i]);      /* other names LLVM takes for the same chips */
    for (auto &c : all) {
      std::unique_ptr<MCSubtargetInfo> x(target->createMCSubtargetInfo(tt, c, ""));
      const MCSchedModel &m = x->getSchedModel();
      outs() << json::Value(json::Object{{"cpu", c}, {"table", (int)m.getProcessorID()}, {"timed", m.hasInstrSchedModel()}, {"width", (int)m.IssueWidth}, {"window", (int)m.MicroOpBufferSize}}) << "\n";
    }
    for (auto &f : s->getAllProcessorFeatures()) outs() << json::Value(json::Object{{"feature", f.key()}, {"about", f.desc()}}) << "\n";
    return 0;
  }
  Kit all("", true);
  hwmode = Kit("", false).sti->getHwMode(MCSubtargetInfo::HwMode_RegInfo);
  std::vector<Timed> chips;
  int part = 0, parts = 1;
  if (argc < 4 || sscanf(argv[3], "%d/%d", &part, &parts) != 2) return 2;
  for (int i = 4; i < argc; i++) chips.push_back({argv[i], std::make_unique<Kit>(argv[i], false)});
  /* Odd operands can crash LLVM's encoder, so each stretch runs in a child. A stretch that dies is done again one opcode at a time. */
  unsigned total = mii->getNumOpcodes();
  auto stretch = [&](unsigned a, unsigned b) {
    int p[2];
    if (pipe(p)) return false;
    pid_t kid = fork();
    if (!kid) {
      close(p[0]);
      signal(SIGSEGV, SIG_DFL); signal(SIGABRT, SIG_DFL);
      std::string s; raw_string_ostream o(s);
      for (unsigned n = a; n < b; n++) form(n, all, chips, o);
      o.flush();
      for (size_t at = 0; at < s.size();) { ssize_t w = write(p[1], s.data() + at, s.size() - at); if (w <= 0) _exit(3); at += w; }
      _exit(0);
    }
    close(p[1]);
    std::string s; char buf[65536]; ssize_t n;
    while ((n = read(p[0], buf, sizeof buf)) > 0) s.append(buf, n);
    close(p[0]);
    int st; waitpid(kid, &st, 0);
    if (st) return false;
    outs() << s; outs().flush();
    return true;
  };
  for (unsigned a = 0; a < total; a += 200) {
    if (a / 200 % parts != (unsigned)part) continue;
    unsigned b = std::min(total, a + 200);
    if (!stretch(a, b)) for (unsigned n = a; n < b; n++) if (!stretch(n, n + 1)) errs() << "lost " << mii->getName(n) << "\n";
  }
}
