// Runs compute kernels on this Mac's GPU for the Python side (metal_run.py): one JSON object a line in, one a line out.
// Only public Metal. Every dispatch is a command buffer of its own, and none is started when the last of its kind says it would take too long.
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <mach/mach_time.h>

static id<MTLDevice> gpu;
static id<MTLCommandQueue> queue;
static NSMutableDictionary<NSString *, id<MTLBuffer>> *buffers;
static NSMutableDictionary<NSString *, id<MTLComputePipelineState>> *pipelines;
static NSUInteger held, most = 2ull << 30;             // bytes in buffers, and the most there may be

static double now(void) {                              // the clock that GPUStartTime uses
    static mach_timebase_info_data_t b;
    if (!b.denom) mach_timebase_info(&b);
    return (double)mach_absolute_time() * b.numer / b.denom * 1e-9;
}

static NSDictionary *no(NSString *why) { return @{@"error": why ?: @"unknown"}; }

static NSDictionary *binding(id<MTLBinding> b) {
    NSMutableDictionary *d = [@{@"name": b.name, @"index": @(b.index), @"used": @(b.used), @"type": @(b.type), @"access": @(b.access)} mutableCopy];
    if (b.type == MTLBindingTypeBuffer) {
        id<MTLBufferBinding> c = (id<MTLBufferBinding>)b;
        d[@"size"] = @(c.bufferDataSize); d[@"align"] = @(c.bufferAlignment); d[@"data"] = @(c.bufferDataType);
    } else if (b.type == MTLBindingTypeThreadgroupMemory) {
        id<MTLThreadgroupBinding> c = (id<MTLThreadgroupBinding>)b;
        d[@"size"] = @(c.threadgroupMemoryDataSize); d[@"align"] = @(c.threadgroupMemoryAlignment);
    }
    return d;
}

static NSDictionary *pipeline(NSDictionary *q) {
    NSError *err = nil;
    id<MTLLibrary> lib = [gpu newLibraryWithURL:[NSURL fileURLWithPath:q[@"library"]] error:&err];
    if (!lib) return no(err.localizedDescription);
    id<MTLFunction> f = [lib newFunctionWithName:q[@"function"]];
    if (!f) return no([NSString stringWithFormat:@"no function %@; there are: %@", q[@"function"], [lib.functionNames componentsJoinedByString:@", "]]);
    MTLComputePipelineReflection *r = nil;
    double t = now();
    id<MTLComputePipelineState> p = [gpu newComputePipelineStateWithFunction:f options:MTLPipelineOptionBindingInfo | MTLPipelineOptionBufferTypeInfo reflection:&r error:&err];
    if (!p) return no(err.localizedDescription);
    pipelines[q[@"id"]] = p;
    NSMutableArray *args = [NSMutableArray array];
    for (id<MTLBinding> b in r.bindings) [args addObject:binding(b)];
    return @{@"seconds": @(now() - t), @"width": @(p.threadExecutionWidth), @"most_threads": @(p.maxTotalThreadsPerThreadgroup),
             @"group_memory": @(p.staticThreadgroupMemoryLength), @"arguments": args};
}

static NSDictionary *buffer(NSDictionary *q) {
    NSUInteger n = [q[@"bytes"] unsignedIntegerValue], old = buffers[q[@"id"]].length;
    if (held - old + n > most) return no(@"that is more than the 2 GB this tool may use");
    id<MTLBuffer> b = [gpu newBufferWithLength:n options:MTLResourceStorageModeShared];
    if (!b) return no(@"macOS gave no memory");
    held += n - old;
    buffers[q[@"id"]] = b;
    if (q[@"file"]) {
        NSData *d = [NSData dataWithContentsOfFile:q[@"file"]];
        if (!d || d.length > n) return no(@"the file for a buffer is missing or longer than it");
        memcpy(b.contents, d.bytes, d.length);
    } else {
        // xorshift, so that the same request always gives the same values
        NSString *fill = q[@"fill"] ?: @"zero";
        uint64_t s = 0x9E3779B97F4A7C15ull ^ ([q[@"seed"] unsignedLongLongValue] * 0xBF58476D1CE4E5B9ull), top = [q[@"below"] unsignedLongLongValue] ?: 1;
        #define NEXT (s ^= s << 13, s ^= s >> 7, s ^= s << 17)
        if ([fill isEqual:@"float"]) { float *p = b.contents; for (NSUInteger i = 0; i < n / 4; i++) p[i] = ((NEXT >> 40) + 1) / 16777217.0f; }
        else if ([fill isEqual:@"half"]) { __fp16 *p = b.contents; for (NSUInteger i = 0; i < n / 2; i++) p[i] = (__fp16)(((NEXT >> 54) + 1) / 1025.0f); }
        else if ([fill isEqual:@"int32"]) { uint32_t *p = b.contents; for (NSUInteger i = 0; i < n / 4; i++) p[i] = (uint32_t)((NEXT >> 16) % top); }
        else if ([fill isEqual:@"int16"]) { uint16_t *p = b.contents; for (NSUInteger i = 0; i < n / 2; i++) p[i] = (uint16_t)((NEXT >> 16) % top); }
        else if ([fill isEqual:@"int8"]) { uint8_t *p = b.contents; for (NSUInteger i = 0; i < n; i++) p[i] = (uint8_t)((NEXT >> 16) % top); }
        else if ([fill isEqual:@"ring"]) {              // every `step` bytes stands the byte offset of the next place, in one random ring
            NSUInteger step = [q[@"step"] unsignedIntegerValue], m = n / step;
            uint32_t *o = malloc(m * 4);
            for (NSUInteger i = 0; i < m; i++) o[i] = (uint32_t)i;
            for (NSUInteger i = m - 1; i > 0; i--) { NSUInteger j = NEXT % i; uint32_t x = o[i]; o[i] = o[j]; o[j] = x; }
            for (NSUInteger i = 0; i < m; i++) *(uint32_t *)((char *)b.contents + (NSUInteger)o[i] * step) = (uint32_t)(o[(i + 1) % m] * step);
            free(o);
        } else if ([fill isEqual:@"record"]) {           // a struct: each field by its own kind, [[offset, "float" or "half" or "int32"...]]
            memset(b.contents, 0, n);
            NSUInteger step = [q[@"step"] unsignedIntegerValue];
            NSArray *fields = q[@"fields"];
            for (NSArray *f in fields) {
                NSUInteger at = [f[0] unsignedIntegerValue];
                char kind = [f[1] isEqual:@"float"] ? 'f' : [f[1] isEqual:@"half"] ? 'h' : [f[1] isEqual:@"int16"] ? 's' : [f[1] isEqual:@"int8"] ? 'b' : 'i';
                NSUInteger wide = kind == 'b' ? 1 : kind == 'h' || kind == 's' ? 2 : 4;
                for (char *p = (char *)b.contents + at, *end = (char *)b.contents + n - wide; p <= end; p += step) switch (kind) {
                    case 'f': *(float *)p = ((NEXT >> 40) + 1) / 16777217.0f; break;
                    case 'h': *(__fp16 *)p = (__fp16)(((NEXT >> 54) + 1) / 1025.0f); break;
                    case 's': *(uint16_t *)p = (uint16_t)((NEXT >> 16) % top); break;
                    case 'b': *(uint8_t *)p = (uint8_t)((NEXT >> 16) % top); break;
                    default: *(uint32_t *)p = (uint32_t)((NEXT >> 16) % top);
                }
            }
        } else memset(b.contents, 0, n);
    }
    return @{@"bytes": @(n), @"held": @(held)};
}

static MTLSize size(NSArray *a) { return MTLSizeMake([a[0] unsignedIntegerValue], [a[1] unsignedIntegerValue], [a[2] unsignedIntegerValue]); }

static NSString *bind(id<MTLComputeCommandEncoder> e, NSDictionary *to) {
    for (NSString *k in to) {
        NSUInteger i = k.integerValue;
        NSDictionary *v = to[k];
        if (v[@"buffer"]) {
            id<MTLBuffer> b = buffers[v[@"buffer"]];
            if (!b) return [NSString stringWithFormat:@"no buffer %@", v[@"buffer"]];
            [e setBuffer:b offset:[v[@"offset"] unsignedIntegerValue] atIndex:i];
        } else {
            NSData *d = [[NSData alloc] initWithBase64EncodedString:v[@"bytes"] options:0];
            [e setBytes:d.bytes length:d.length atIndex:i];
        }
    }
    return nil;
}

// One command buffer with `copies` of a dispatch, not yet handed over. nil and a reason in `bad` when it can't be built.
static id<MTLCommandBuffer> built(NSDictionary *r, NSString **bad) {
    id<MTLComputePipelineState> p = pipelines[r[@"pipeline"]];
    id<MTLCommandBuffer> c = [queue commandBuffer];
    id<MTLComputeCommandEncoder> e = [c computeCommandEncoderWithDispatchType:MTLDispatchTypeConcurrent];
    [e setComputePipelineState:p];
    *bad = bind(e, r[@"bind"]);
    for (NSString *k in r[@"groups"]) [e setThreadgroupMemoryLength:[r[@"groups"][k] unsignedIntegerValue] atIndex:k.integerValue];
    NSUInteger copies = MAX(1u, [r[@"copies"] unsignedIntegerValue]);
    if (!*bad) for (NSUInteger k = 0; k < copies; k++) [e dispatchThreads:size(r[@"grid"]) threadsPerThreadgroup:size(r[@"group"])];
    [e endEncoding];
    return *bad ? nil : c;
}

static NSString *fits(NSDictionary *r) {
    id<MTLComputePipelineState> p = pipelines[r[@"pipeline"]];
    if (!p) return [NSString stringWithFormat:@"no pipeline %@", r[@"pipeline"]];
    MTLSize g = size(r[@"group"]);
    if (!g.width || g.width * g.height * g.depth > p.maxTotalThreadsPerThreadgroup) return [NSString stringWithFormat:@"a threadgroup of this kernel holds at most %lu threads", (unsigned long)p.maxTotalThreadsPerThreadgroup];
    return nil;
}

// How long the reference takes now, which says how fast the GPU's clock is.
static double reference(NSDictionary *r) {
    NSString *bad = nil;
    id<MTLCommandBuffer> c = built(r, &bad);
    [c commit];
    [c waitUntilCompleted];
    return c.GPUEndTime - c.GPUStartTime;
}

// {"runs": [{"id", "pipeline", "grid", "group", "bind", "copies"}], "samples", "limit": seconds a command buffer may take, "budget": seconds in all,
//  "reference": a run done between the others, "warm": seconds of the reference without a pause before the first, because the GPU's clock only rises under load}
static NSDictionary *run(NSDictionary *q) {
    NSArray *runs = q[@"runs"];
    NSDictionary *ref = q[@"reference"];
    NSUInteger samples = [q[@"samples"] unsignedIntegerValue], n = runs.count;
    double limit = [q[@"limit"] doubleValue] ?: 0.3, budget = [q[@"budget"] doubleValue] ?: 5, warm = [q[@"warm"] doubleValue];
    NSMutableDictionary *out = [NSMutableDictionary dictionary];
    NSString *bad = ref ? fits(ref) : nil;
    for (NSDictionary *r in runs) { bad = bad ?: fits(r); out[r[@"id"]] = [NSMutableArray array]; }
    if (bad) return no(bad);
    if (ref && warm > 0) {
        NSMutableArray<id<MTLCommandBuffer>> *going = [NSMutableArray array];
        for (double t = now(); now() - t < MIN(warm, 1.0);) @autoreleasepool {
            id<MTLCommandBuffer> c = built(ref, &bad);
            if (!c) return no(bad);
            [c commit];
            [going addObject:c];
            if (going.count > 3) { [going[0] waitUntilCompleted]; [going removeObjectAtIndex:0]; }      // never far ahead, so the screen gets its turn
        }
        [going.lastObject waitUntilCompleted];
    }
    double start = now(), before = ref ? reference(ref) : 0;
    NSString *stopped = nil;
    for (NSUInteger s = 0; s < samples && !stopped; s++) for (NSUInteger j = 0; j < n && !stopped; j++) @autoreleasepool {
        NSDictionary *r = runs[s % 2 ? n - 1 - (j + s / 2) % n : (j + s / 2) % n];              // each round in another order, so that drift hits all alike
        if (now() - start > budget) { stopped = @"budget"; break; }
        double t0 = now();
        id<MTLCommandBuffer> c = built(r, &bad);
        if (!c) return no(bad);
        double t1 = now();
        [c commit];
        double t2 = now();
        [c waitUntilCompleted];
        double t3 = now();
        if (c.status != MTLCommandBufferStatusCompleted) return @{@"error": c.error.localizedDescription ?: @"the GPU gave up", @"run": r[@"id"], @"code": @(c.error.code)};
        double took = c.GPUEndTime - c.GPUStartTime, after = ref ? reference(ref) : 0;
        // seconds: on the GPU; building the command buffer; handing it over; from there to the GPU's start; from its end until this thread knew; the reference around it
        [out[r[@"id"]] addObject:@[@(took), @(t1 - t0), @(t2 - t1), @(MAX(0, c.GPUStartTime - t2)), @(MAX(0, t3 - c.GPUEndTime)), @((before + after) / 2), @(t0)]];
        before = after;
        if (took > limit) stopped = [NSString stringWithFormat:@"%@ took %.3f s", r[@"id"], took];
    }
    return stopped ? @{@"samples": out, @"stopped": stopped} : @{@"samples": out};
}

// {"run", "seconds"}: the same dispatch again and again without a pause, for the energy counter, which is too slow for a single one
static NSDictionary *again(NSDictionary *q) {
    NSString *bad = fits(q[@"run"]);
    if (bad) return no(bad);
    NSMutableArray<id<MTLCommandBuffer>> *going = [NSMutableArray array];
    NSUInteger count = 0;
    double start = now(), busy = 0;
    while (now() - start < MIN([q[@"seconds"] doubleValue], 1.0) || going.count) @autoreleasepool {
        if (now() - start < MIN([q[@"seconds"] doubleValue], 1.0)) {
            id<MTLCommandBuffer> c = built(q[@"run"], &bad);
            if (!c) return no(bad);
            [c commit];
            [going addObject:c];
            count++;
            if (going.count < 3) continue;
        }
        [going[0] waitUntilCompleted];
        if (going[0].status != MTLCommandBufferStatusCompleted) return no(going[0].error.localizedDescription);
        busy += going[0].GPUEndTime - going[0].GPUStartTime;
        [going removeObjectAtIndex:0];
    }
    return @{@"count": @(count), @"seconds": @(now() - start), @"busy": @(busy)};
}

static NSDictionary *info(void) {
    NSMutableArray *sets = [NSMutableArray array], *at = [NSMutableArray array], *families = [NSMutableArray array];
    for (id<MTLCounterSet> s in gpu.counterSets) [sets addObject:@{@"name": s.name, @"counters": [s.counters valueForKey:@"name"]}];
    NSArray *points = @[@"stage", @"draw", @"dispatch", @"tile", @"blit"];
    for (NSUInteger i = 0; i < 5; i++) if ([gpu supportsCounterSampling:(MTLCounterSamplingPoint)i]) [at addObject:points[i]];
    for (int f = 1001; f <= 1012; f++) if ([gpu supportsFamily:(MTLGPUFamily)f]) [families addObject:[NSString stringWithFormat:@"apple%d", f - 1000]];
    return @{@"name": gpu.name, @"architecture": gpu.architecture.name, @"unified": @(gpu.hasUnifiedMemory), @"group_memory": @(gpu.maxThreadgroupMemoryLength),
             @"most_buffer": @(gpu.maxBufferLength), @"working_set": @(gpu.recommendedMaxWorkingSetSize), @"counter_sets": sets, @"counters_at": at, @"families": families,
             @"system": NSProcessInfo.processInfo.operatingSystemVersionString};
}

int main(void) {
    @autoreleasepool {
        gpu = MTLCreateSystemDefaultDevice();
        queue = [gpu newCommandQueue];
        buffers = [NSMutableDictionary dictionary];
        pipelines = [NSMutableDictionary dictionary];
        char *line = NULL;
        size_t room = 0;
        while (getline(&line, &room, stdin) > 0) @autoreleasepool {
            NSDictionary *q = [NSJSONSerialization JSONObjectWithData:[NSData dataWithBytes:line length:strlen(line)] options:0 error:nil], *a;
            NSString *what = q[@"do"];
            if (!gpu) a = no(@"Metal found no GPU");
            else if ([what isEqual:@"info"]) a = info();
            else if ([what isEqual:@"pipeline"]) a = pipeline(q);
            else if ([what isEqual:@"buffer"]) a = buffer(q);
            else if ([what isEqual:@"run"]) a = run(q);
            else if ([what isEqual:@"again"]) a = again(q);
            else if ([what isEqual:@"read"]) {
                id<MTLBuffer> b = buffers[q[@"id"]];
                NSUInteger n = MIN(b.length, [q[@"bytes"] unsignedIntegerValue]);
                a = b ? @{@"bytes": [[NSData dataWithBytesNoCopy:b.contents length:n freeWhenDone:NO] base64EncodedStringWithOptions:0]} : no(@"no such buffer");
            } else if ([what isEqual:@"drop"]) {
                held -= buffers[q[@"id"]].length; [buffers removeObjectForKey:q[@"id"]]; a = @{};
            } else a = no(@"unknown request");
            NSData *d = [NSJSONSerialization dataWithJSONObject:a options:0 error:nil];
            fwrite(d.bytes, 1, d.length, stdout); fputc('\n', stdout); fflush(stdout);
        }
    }
    return 0;
}
