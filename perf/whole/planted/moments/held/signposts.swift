// 800 frames marked with Apple's own signposts. One in 100 decodes a large picture. An event marks each of those.
import Foundation
import os

let signs = OSSignposter(subsystem: "planted", category: "frames")

@inline(never) func draw(_ n: Int) -> Double { var x = 1.0; for _ in 0..<n { x = x * 1.0000001 + 0.5 }; return x }
@inline(never) func decodePicture(_ n: Int) -> Double { var x = 2.0; for _ in 0..<n { x = x * 1.0000002 + 0.25 }; return x }

var total = 0.0
for i in 0..<800 {
    let state = signs.beginInterval("frame")
    total += draw(200_000)
    if i % 100 == 50 {
        signs.emitEvent("picture")
        total += decodePicture(9_000_000)
    }
    signs.endInterval("frame", state)
}
print(total)
