Recorded elsewhere and cut down, to test the parsers. They are data, not something this tool measured.

| File | From | What was kept |
| --- | --- | --- |
| `blackhole_matmul/` | the `BH_DEMO_bge_m3` demo report of tenstorrent/ttnn-visualizer at 6af19ba (Apache-2.0) | 2 of 4 programs, 33 of 110 cores, 3 of them from the column whose clock starts elsewhere. Of the outputs, only the shape, format and place were kept. `db.sqlite` is that run's memory report: the same 2 programs (operations 8 and 15), the L1 rows and tensors only, and of each graph the nodes for functions, circular buffers and the launch |
| `wormhole_n300/` | the `WH_DEMO_N300-LLAMA` demo report, same place; a 13-column log from 2025 | 3 programs, up to 12 cores of each chip |
| `noc_allgather.json` | a NoC trace from tenstorrent/tt-npe at df6b7e7 (Apache-2.0) | all of it, without spaces |

The Apache-2.0 files are Tenstorrent's work, changed only by the cuts above. The licence is in [LICENSE-APACHE](LICENSE-APACHE).
