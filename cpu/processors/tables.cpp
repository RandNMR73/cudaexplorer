/* tables.cpp: which timing table LLVM uses for each chip it names, as JSON lines. tables.py compiles and runs it; nothing else does.

     tables TRIPLE CPU...

   LLVM keeps one MCSchedModel for each table and points every chip that shares it at the same one. So two chips with the same
   address use the same table: nothing is inferred from their names or from how their numbers look. The names of the table's
   ports are printed too, because LLVM's authors start them with the chip's name (Zn4ALU0, SPRPort00). */
#include "llvm/MC/MCSchedule.h"
#include "llvm/MC/MCSubtargetInfo.h"
#include "llvm/MC/TargetRegistry.h"
#include "llvm/Support/JSON.h"
#include "llvm/Support/TargetSelect.h"
#include "llvm/Support/raw_ostream.h"
#include <map>
using namespace llvm;

int main(int argc, char **argv) {
  if (argc < 2) return 2;
  InitializeAllTargetInfos();
  InitializeAllTargetMCs();
  std::string err;
  Triple tt(argv[1]);
  const Target *t = TargetRegistry::lookupTarget(tt, err);
  if (!t) { errs() << err << "\n"; return 1; }
  std::unique_ptr<MCSubtargetInfo> none(t->createMCSubtargetInfo(tt, "", ""));
  std::map<const MCSchedModel *, int> seen;
  auto say = [&](const std::string &cpu) {
    std::unique_ptr<MCSubtargetInfo> s(t->createMCSubtargetInfo(tt, cpu, ""));
    const MCSchedModel *m = &s->getSchedModel();
    json::Array ports, has;
    if (m->hasInstrSchedModel())
      for (unsigned i = 1; i < m->getNumProcResourceKinds() && i <= 6; i++) ports.push_back(m->getProcResource(i)->Name);
    for (auto &f : s->getEnabledProcessorFeatures()) has.push_back(f->key());
    outs() << json::Value(json::Object{{"cpu", cpu}, {"table", seen.try_emplace(m, (int)seen.size()).first->second}, {"timed", m->hasInstrSchedModel()},
                                       {"width", (int)m->IssueWidth}, {"window", (int)m->MicroOpBufferSize}, {"ports", std::move(ports)}, {"has", std::move(has)}}) << "\n";
  };
  for (auto &c : none->getAllProcessorDescriptions()) say(StringRef(c.key()).str());
  for (int i = 2; i < argc; i++) say(argv[i]);            /* other names LLVM takes for the same chips */
}
