"""python3 -m unittest discover -s forensics/tests: the catalogue, the readers on made-up answers, the verdicts, and that no unit's own numbers get out."""
import copy
import importlib.util
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE.parent), str(HERE)]
import fake_nvidia  # noqa: E402
import forensic  # noqa: E402
import forensic_api  # noqa: E402
import forensic_read  # noqa: E402
import forensic_time  # noqa: E402
import nvidia_probe  # noqa: E402

UUID, SERIAL, ECID = "GPU-1b2c3d4e-0011-2233-4455-66778899aabb", "C02XG0FDJGH7", "0x001A2B3C4D5E6F70"

SYSCTL = """machdep.cpu.brand_string: {brand}
hw.cpufamily: {family}
hw.perflevel0.physicalcpu_max: {p}
hw.perflevel0.l2cachesize: 16777216
hw.perflevel0.cpusperl2: {p2}
hw.perflevel1.physicalcpu_max: {e}
hw.perflevel1.l2cachesize: 4194304
hw.perflevel1.cpusperl2: {e}
kern.version: Darwin Kernel Version 24.6.0: root:xnu-1/RELEASE_ARM64_{soc}
"""


def fake_mac(brand, soc, family, p, e, conf, count, p2=None):
    """A Mac's answers with numbers of its own planted in every one of them."""
    def run(*cmd):
        if "sysctl" in cmd[0]:
            return SYSCTL.format(brand=brand, soc=soc, family=family, p=p, e=e, p2=p2 or p)
        if "AGXAccelerator" in cmd:
            return f'  "gpu-core-count" = {count}\n  "IOPlatformSerialNumber" = "{SERIAL}"\n  "GPUConfigurationVariable" = {{{conf}}}\n  "uuid" = "{UUID}"\n'
        if "cpus" in cmd:
            hexed = lambda n: n.to_bytes(4, "little").hex()          # noqa: E731
            rows = "".join(f"  +-o cpu{i}@{i:x}  <class IOPlatformDevice>\n" for i in range(p)) + "".join(f"  +-o cpu{p + i}@{0x100 + i:x}  <class IOPlatformDevice>\n" for i in range(e))
            return f'  "p-core-count" = <{hexed(p)}>\n  "e-core-count" = <{hexed(e)}>\n  "unique-chip-id" = <{ECID[2:]}>\n{rows}'
        return f'"ANEDevicePropertyNumANECores"=16,"ECID"={ECID}'
    return run


def probe(fake, name="NVIDIA L4", cores=7424):
    d = nvidia_probe.Driver(ioctl=fake)
    gpus = [{"driver": d.read(s)} for s in d.gpus()]
    d.close()
    gpus[0]["nvml"] = {"name": name, "cores": cores, "bus_width": 192, "mig": False}
    return {"format": "nvidia-probe/1", "example": True, "driver": "made up", "gpus": gpus, "problems": [], "calls": d.log}


def judged(raw, **k):
    return forensic.verdict(forensic_read.load(raw), **k)["chips"][0]


def row(v, level):
    r = next(r for r in v["levels"] if r["level"] == level)
    return r["on"], r["full"], r["off"]


class Catalogue(unittest.TestCase):
    def test_every_number_has_a_source(self):
        cat = forensic.catalogue()
        for d in cat["dies"]:
            for part in [d["design"], *(p["on"] for p in d["products"])]:
                self.assertTrue(part, d["id"])
                for lv, pair in part.items():
                    self.assertIn(lv, cat["levels"])
                    self.assertEqual(len(pair), 2, (d["id"], lv))
                    self.assertIsInstance(pair[0], int)
                    s = forensic.source(pair[1])
                    self.assertTrue(s["text"], (d["id"], lv))
                    self.assertTrue(s["kind"] == "inferred" or s["link"], (d["id"], lv))
            for x in d["disputes"]:
                self.assertGreaterEqual(len(x["values"]), 2)
                self.assertTrue(all(forensic.source(s)["text"] for _, s in x["values"]) and x["note"])

    def test_no_product_has_more_than_its_die(self):
        for d in forensic.catalogue()["dies"]:
            for p in d["products"]:
                for lv, (n, _) in p["on"].items():
                    if lv in d["design"]:
                        self.assertLessEqual(n, d["design"][lv][0], (d["id"], p["name"], lv))

    def test_layout_adds_up(self):
        for d in forensic.catalogue()["dies"]:
            n = 1
            for lv, k in zip(d["layout"]["levels"], d["layout"]["each"]):
                n *= k
                if lv in d["design"] and "short" not in d["layout"]:
                    self.assertEqual(n, d["design"][lv][0], (d["id"], lv))

    def test_ids_are_one_die_each(self):
        seen = [json.dumps({k: v for k, v in d["match"].items() if k != "cpufamily"}) for d in forensic.catalogue()["dies"]]
        self.assertEqual(len(seen), len(set(seen)))

    def test_exported_files_are_current(self):
        for d in forensic.catalogue()["dies"]:
            f = ROOT / f"chips/die-{d['id']}.json"
            self.assertEqual(json.loads(f.read_text()), forensic.export(d), "run python3 explorer.py forensics export")

    def test_export_is_the_shared_format(self):
        for d in forensic.catalogue()["dies"]:
            x = forensic.export(d)
            self.assertEqual(set(x), {"id", "name", "maker", "kind", "page", "units", "facts", "curves"})
            ids = {u["id"] for u in x["units"]}
            self.assertTrue(all(u["parent"] is None or u["parent"] in ids for u in x["units"]))
            self.assertTrue(all(f["kind"] in ("measured", "documented", "modelled", "unknown") and f["source"] and (f["unit"] is None or f["unit"] in ids) for f in x["facts"]))


class Apple(unittest.TestCase):
    def read(self, *a, **k):
        return forensic.verdict({"format": "chip-reading/1", "chips": forensic_read.mac(fake_mac(*a, **k))})["chips"][0]

    def test_all_on(self):
        v = self.read("Apple M3", "T8122", -97304226, 4, 4, '"num_gps"=4,"num_cores"=10,"num_mgpus"=1,"core_mask_list"=(1023),"num_frags"=10', 10)
        self.assertEqual((v["die"], v["sure"], row(v, "gpu_core")), ("m3", "high", (10, 10, 0)))
        self.assertEqual([p["name"] for p in v["products"] if p["fits"]], ["M3, 10 GPU cores"])
        self.assertEqual(v["off"][0]["slots"], [])

    def test_public_m2_pro(self):                                      # the masks in ollama issue 3517
        v = self.read("Apple M2 Pro", "T6020", -634136515, 8, 4, '"num_cores"=20,"num_mgpus"=2,"core_mask_list"=(1023,511)', 19, p2=4)
        self.assertEqual((row(v, "gpu_core"), v["off"][0]["slots"], v["sure"]), ((19, 20, 1), [[1, 9]], "high"))
        self.assertEqual(v["disagreements"], [])

    def test_public_m3_max(self):                                      # the masks in linux-aurora issue 333
        v = self.read("Apple M3 Max", "T6034", 1912690738, 10, 4, '"num_cores"=40,"num_mgpus"=4,"core_mask_list"=(509,509,493,493)', 30, p2=5)
        self.assertEqual((row(v, "gpu_core"), row(v, "p_core")), ((30, 40, 10), (10, 12, 2)))
        self.assertEqual(v["off"][0]["slots"], [[0, 1], [0, 9], [1, 1], [1, 9], [2, 1], [2, 4], [2, 9], [3, 1], [3, 4], [3, 9]])
        self.assertEqual([p["name"] for p in v["products"] if p["fits"]], ["M3 Max, 14 CPU and 30 GPU cores"])

    def test_disagreement_lowers_the_certainty(self):
        v = self.read("Apple M3", "T8122", -97304226, 4, 4, '"num_cores"=12,"num_mgpus"=1,"core_mask_list"=(1023)', 10)
        self.assertEqual(v["sure"], "low")
        self.assertIn("design has 12", v["disagreements"][0])

    @unittest.skipUnless(sys.platform == "darwin" and forensic_read.platform.machine() == "arm64", "an Apple silicon Mac")
    def test_this_mac(self):
        v = forensic.verdict(forensic_read.here())["chips"][0]
        self.assertTrue(v["die"], v["name"])
        self.assertEqual(v["disagreements"], [])


class Nvidia(unittest.TestCase):
    def test_l4(self):
        v = judged(probe(fake_nvidia.l4()))
        self.assertEqual((v["die"], row(v, "gpc"), row(v, "tpc"), row(v, "sm")), ("ad104", (5, 5, 0), (29, 30, 1), (58, 60, 2)))
        self.assertEqual((v["off"][0]["slots"], v["disagreements"], v["sure"]), ([[2, 4]], [], "high"))
        self.assertEqual(v["products"][0]["name"], "L4")
        self.assertIn("GeForce RTX 4080 Laptop GPU", [p["name"] for p in v["products"] if p["fits"]])

    def test_a_whole_gpc_off(self):
        v = judged(probe(fake_nvidia.rtx5090(), "NVIDIA GeForce RTX 5090", 21760))
        self.assertEqual((row(v, "gpc"), row(v, "tpc"), row(v, "sm"), v["off"][0]["missing"]), ((11, 12, 1), (85, 96, 11), (170, 192, 22), [7]))
        self.assertEqual([p["name"] for p in v["products"] if p["fits"]], ["GeForce RTX 5090"])
        self.assertTrue(any("GPC 11 11111 111." in e["text"] for e in v["evidence"]), "all masks are shown, to the last")

    def test_newer_info_call(self):
        self.assertEqual(row(judged(probe(fake_nvidia.l4(old_info=False))), "sm"), (58, 60, 2))

    def test_refused_masks_leave_the_counts(self):
        v = judged(probe(fake_nvidia.l4(refuse=(0x2080122A, 0x2080122B, 0x20803801, 0x20801346))))
        self.assertEqual((row(v, "sm"), v["off"]), ((58, 60, 2), []))
        self.assertTrue(any("failed" in n for n in v["notes"]))

    def test_name_and_counts_that_differ(self):
        v = judged(probe(fake_nvidia.l4(), "NVIDIA GeForce RTX 4070 Ti"))
        self.assertEqual(v["sure"], "low")
        self.assertIn("SMs: 60 in the product, 58 here", v["disagreements"][0])

    def test_split_gpu_is_not_forensics(self):
        raw = probe(fake_nvidia.l4())
        raw["gpus"][0]["nvml"]["mig"] = True
        v = judged(raw)
        self.assertEqual((v["sure"], [p for p in v["products"] if p["fits"]]), ("low", []))

    def test_probe_only_reads(self):
        fake = fake_nvidia.l4()
        probe(fake)
        self.assertLessEqual(set(fake.sent), {0x201, 0x205, 0x20801701, 0x20801201, 0x20801228, 0x2080122A, 0x2080122B, 0x20801301, 0x20801303, 0x20801346, 0x20803801})
        code = (HERE.parent / "nvidia_probe.py").read_text()
        self.assertNotRegex(code, r"GetUUID|GetSerial|nvmlDeviceSet|GetBoardPartNumber")
        self.assertEqual(set(re.findall(r"^import (\w+)", code, re.M)), {"ctypes", "json", "os", "struct", "sys"})

    def test_probe_runs_alone_without_a_card(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp, "alone.py")
            f.write_bytes((HERE.parent / "nvidia_probe.py").read_bytes())
            got = subprocess.run([sys.executable, "-I", str(f)], capture_output=True, text=True)
            self.assertIn("nvml", " ".join(json.loads(got.stdout)["problems"]))

    def test_samples_are_marked(self):
        for f in (HERE / "samples").glob("*.json"):
            self.assertTrue(json.loads(f.read_text())["example"], f.name)


class Linux(unittest.TestCase):
    def tree(self, tmp, files):
        for name, text in files.items():
            f = Path(tmp, name)
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text)
        return forensic.verdict({"format": "chip-reading/1", "chips": forensic_read.linux(tmp)})["chips"]

    def cpu(self, family, model, name, apic, share, l3="32768K", vendor="AuthenticAMD"):
        files = {"proc/cpuinfo": "\n\n".join(f"processor\t: {i}\nvendor_id\t: {vendor}\ncpu family\t: {family}\nmodel\t\t: {model}\nmodel name\t: {name}\napicid\t\t: {a}\nSerial\t\t: {SERIAL}" for i, a in enumerate(apic))}
        for i in range(len(apic)):
            group = next(g for g in share if i in g)
            at = f"sys/devices/system/cpu/cpu{i}/"
            files[at + "topology/thread_siblings_list"] = str(i)
            files[at + "cache/index3/shared_cpu_list"] = f"{group[0]}-{group[-1]}"
            files[at + "cache/index3/size"] = l3
        return files

    def test_a_ccd_with_two_cores_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            v = self.tree(tmp, self.cpu(25, 0x21, "AMD Ryzen 5 5600X 6-Core Processor", [0, 1, 2, 4, 5, 6], [range(6)]))[0]
        self.assertEqual((v["die"], row(v, "core"), v["off"][0]["slots"]), ("zen3ccd", (6, 8, 2), [[0, 3], [0, 7]]))
        self.assertEqual([p["name"] for p in v["products"] if p["fits"]], ["Ryzen 5 5600X"])

    def test_two_ccds(self):
        with tempfile.TemporaryDirectory() as tmp:
            v = self.tree(tmp, self.cpu(25, 0x61, "AMD Ryzen 9 7950X", range(16), [range(8), range(8, 16)]))[0]
        self.assertEqual((v["die"], row(v, "core"), row(v, "ccx")), ("zen4ccd", (16, 16, 0), (2, 2, 0)))

    def test_unknown_processor_is_said_to_be_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            v = self.tree(tmp, self.cpu(6, 143, "Intel(R) Xeon(R) Platinum 8480+", range(8), [range(8)], "107520K", "GenuineIntel"))[0]
        self.assertEqual((v["die"], v["sure"], v["products"]), (None, "unknown", []))

    def test_amd_gpus(self):
        def node(**k):
            return "\n".join(f"{a} {b}" for a, b in {**k, "unique_id": 12345678901234567890, "location_id": 768}.items())
        with tempfile.TemporaryDirectory() as tmp:
            at = "sys/class/kfd/kfd/topology/nodes/"
            got = self.tree(tmp, {at + "0/properties": node(cpu_cores_count=16, simd_count=0),
                                  at + "1/properties": node(simd_count=168, simd_per_cu=2, array_count=12, cu_per_simd_array=8, gfx_target_version=110000, device_id=29772),
                                  at + "2/properties": node(simd_count=440, simd_per_cu=4, array_count=4, cu_per_simd_array=28, gfx_target_version=90010, device_id=29704)})
        self.assertEqual([(v["die"], row(v, "cu")) for v in got], [("navi31", (84, 96, 12)), ("mi200", (110, 112, 2))])
        self.assertEqual([p["name"] for p in got[0]["products"] if p["fits"]], ["Radeon RX 7900 XT"])
        self.assertEqual([p["name"] for p in got[1]["products"] if p["fits"]], ["Instinct MI250X"])
        self.assertNotIn("12345678901234567890", json.dumps(got))


class Private(unittest.TestCase):
    """Numbers of one person's chip are dropped wherever they are."""

    def test_a_mac_full_of_them(self):
        chips = forensic_read.mac(fake_mac("Apple M3", "T8122", -97304226, 4, 4, '"num_cores"=10,"num_mgpus"=1,"core_mask_list"=(1023)', 10))
        self.clean(json.dumps(chips))

    def test_a_file_full_of_them(self):
        raw = {"format": "chip-reading/1", "serial": SERIAL, "chips": [{"maker": "NVIDIA", "kind": "gpu", "name": f"L4 {UUID}", "uuid": UUID, "ids": {"arch": 400, "impl": 4, "pci_device": SERIAL, "ecid": ECID, "die_id": 7},
               "units": [{"level": "sm", "on": 58, "design": None, "groups": None, "kind": "read", "how": f"from {SERIAL}", "serial": SERIAL}, {"level": UUID, "on": 1}], "notes": [f"card {ECID}", f"the serial is {SERIAL}", "fine"]}]}
        for got in (forensic.clean(raw), forensic.verdict(raw), forensic_api.opened({"text": json.dumps(raw)})):
            self.clean(json.dumps(got))
        self.assertEqual(forensic.clean(raw)["chips"][0]["notes"], ["fine"])

    def test_a_probe_file_full_of_them(self):
        raw = probe(fake_nvidia.l4())
        raw.update(uuid=UUID, serial=SERIAL)
        raw["gpus"][0]["nvml"].update(uuid=UUID, serial=SERIAL, name=f"NVIDIA L4 {SERIAL}")
        raw["gpus"][0]["driver"]["ecid"] = ECID
        self.clean(json.dumps(forensic_api.opened({"text": json.dumps(raw)})))

    def test_what_is_in_the_repository(self):
        for f in [*HERE.parent.rglob("*.json"), *(ROOT / "chips").glob("die-*.json")]:
            for text in re.findall(r'"((?:[^"\\]|\\.)*)"', f.read_text(encoding="utf-8")):
                if not text.startswith("http"):
                    self.assertIsNone(re.search(r"GPU-[0-9a-f]{8}|[0-9a-f]{8}-[0-9a-f]{4}-", text), f"{f.name}: {text}")

    @unittest.skipUnless(sys.platform == "darwin", "a Mac")
    def test_the_real_reading(self):
        text = json.dumps(forensic.verdict(forensic_read.here()))
        self.assertIsNone(forensic.SECRET.search(re.sub(r"https?://[^\"]+", "", text)))

    def clean(self, text):
        for secret in (UUID, SERIAL, ECID, ECID[2:], "66778899aabb"):
            self.assertNotIn(secret.lower(), text.lower())


class Bad(unittest.TestCase):
    def test_files_that_are_not_readings(self):
        for raw in ({}, [], {"format": "chip-reading/1"}, {"format": "chip-reading/1", "chips": 3}):
            with self.assertRaises(forensic.Refused):
                forensic.verdict(forensic_read.load(raw))
        for raw in ({"format": "nvidia-probe/1", "gpus": [3]}, {"format": "nvidia-probe/1", "gpus": [{"nvml": {"cores": "many"}}]}):
            with self.assertRaises(forensic.Refused):
                forensic_read.load(raw)
        forensic.verdict({"format": "chip-reading/1", "chips": [None, {}, {"ids": {}, "units": [None, {"level": "sm", "on": -1, "groups": [[1], 5]}]}]})


class Timing(unittest.TestCase):
    def pairs(self, slow, noise=0):
        return [f"{a} {b} {(50 if (a < 4) == (b < 4) else slow) + (i % 3) * noise}" for a in range(8) for b in range(a + 1, 8) for i in range(9)]

    def test_two_clusters(self):
        got = forensic_time.clusters(self.pairs(150, 4))
        self.assertEqual((got["groups"], len(got["pairs"])), ([[0, 1, 2, 3], [4, 5, 6, 7]], 28))

    def test_no_clusters_is_said(self):
        got = forensic_time.clusters(self.pairs(52, 1))
        self.assertIsNone(got["groups"])
        self.assertIn("no clusters", got["why"])

    def test_steps(self):
        size = [2 ** e * k // 4 for e in range(14, 28) for k in (4, 5, 6, 7)]
        ns = [1 if s <= 131072 else 5 if s <= 16 << 20 else 100 for s in size]
        ns[5] = 9                                                       # another program in the way: not a step
        got = forensic_time.steps([f"{a} {b}" for a, b in zip(size, ns)])["steps"]
        self.assertEqual([x["bytes"] for x in got], [131072, 16 << 20])


class Command(unittest.TestCase):
    def run_(self, *args):
        return subprocess.run([sys.executable, str(ROOT / "explorer.py"), "forensics", *args], capture_output=True, text=True, timeout=60)

    def test_saved_reading(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp, "r.json")
            f.write_text(json.dumps(probe(fake_nvidia.l4())))
            got = self.run_(str(f))
            self.assertIn("MADE-UP", got.stdout)
            self.assertIn("group 2: 4", got.stdout)
            again = Path(tmp, "again.json")
            self.assertEqual(self.run_(str(f), "--save", str(again)).returncode, 0)
            self.assertEqual(json.loads(self.run_(str(again), "--json").stdout), json.loads(self.run_(str(f), "--json").stdout))

    def test_dies(self):
        self.assertIn("188", self.run_("dies", "GB202").stdout)
        self.assertIn("no die called", self.run_("dies", "nope").stderr)


if __name__ == "__main__":
    unittest.main()
