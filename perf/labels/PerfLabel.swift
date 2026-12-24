// Your own labels for the profiler, in Swift. Copy this file into a program. Labels made with Apple's OSSignposter are read as they are and don't need it.
//
//     Perf.region("request") { ... }           a region. It gives back what the block does
//     Perf.region("train", i) { ... }          the same, with a number: a training step, a frame, a batch
//     Perf.event("cache miss")                 a moment
//     Perf.value("queue", Double(n))           a number that changes
//
// Without the profiler each one is a load and a branch. Not across an `await`: the work can go on on another thread. OSSignposter's intervals can.
import Darwin

public enum Perf {
    private struct Hooks {
        var version: UInt32
        var name: @convention(c) (UnsafePointer<CChar>, UnsafePointer<CChar>, Int32) -> UInt32
        var begin: @convention(c) (UInt32, Int64) -> Void
        var end: @convention(c) (UInt32) -> Void
        var frame: @convention(c) (UInt32, Int64) -> Void
        var event: @convention(c) (UInt32, Int64) -> Void
        var value: @convention(c) (UInt32, Double) -> Void
    }
    private static let hooks: UnsafePointer<Hooks>? = {
        guard let f = dlsym(UnsafeMutableRawPointer(bitPattern: -2), "perf_label_hooks") else { return nil }
        return unsafeBitCast(f, to: (@convention(c) () -> UnsafeRawPointer?).self)()?.assumingMemoryBound(to: Hooks.self)
    }()
    private static func id(_ h: UnsafePointer<Hooks>, _ name: StaticString, _ file: StaticString, _ line: Int32) -> UInt32 {
        name.withUTF8Buffer { n in file.withUTF8Buffer { f in
            n.baseAddress!.withMemoryRebound(to: CChar.self, capacity: n.count + 1) { n in
                f.baseAddress!.withMemoryRebound(to: CChar.self, capacity: f.count + 1) { f in h.pointee.name(n, f, line) }
            }
        } }
    }
    @inline(__always)
    public static func region<R>(_ name: StaticString, _ number: Int = Int.min, file: StaticString = #filePath, line: Int32 = #line, _ work: () throws -> R) rethrows -> R {
        guard let h = hooks else { return try work() }
        let i = id(h, name, file, line)
        h.pointee.begin(i, Int64(number))
        defer { h.pointee.end(i) }
        return try work()
    }
    @inline(__always)
    public static func event(_ name: StaticString, file: StaticString = #filePath, line: Int32 = #line) {
        if let h = hooks { h.pointee.event(id(h, name, file, line), Int64.min) }
    }
    @inline(__always)
    public static func value(_ name: StaticString, _ number: Double, file: StaticString = #filePath, line: Int32 = #line) {
        if let h = hooks { h.pointee.value(id(h, name, file, line), number) }
    }
}
