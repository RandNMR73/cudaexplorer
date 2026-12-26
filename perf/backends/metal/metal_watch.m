// Loaded into a program that uses Metal (DYLD_INSERT_LIBRARIES): notes when each command buffer was handed over, ran and was known to be done, which kernels it
// held, what was copied, and when the program stood waiting. It only adds notes around Metal's public calls; nothing the program does is changed.
// Metal's own classes are private, so they are found from the first objects made, and the public selectors on them are wrapped.
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import <objc/runtime.h>
#include <mach/mach_time.h>
#include <os/lock.h>

static FILE *out;
static os_unfair_lock lock = OS_UNFAIR_LOCK_INIT;
static char NAME, NOTES;                                 // keys of what is tied to a pipeline and to a command buffer

static double now(void) {
    static mach_timebase_info_data_t b;
    if (!b.denom) mach_timebase_info(&b);
    return (double)mach_absolute_time() * b.numer / b.denom * 1e-9;
}

static void note(NSDictionary *d) {
    NSData *x = [NSJSONSerialization dataWithJSONObject:d options:0 error:nil];
    os_unfair_lock_lock(&lock);
    if (out) { fwrite(x.bytes, 1, x.length, out); fputc('\n', out); }
    os_unfair_lock_unlock(&lock);
}

@interface KXNotes : NSObject
@property NSMutableDictionary<NSString *, NSMutableArray *> *kernels;      // name -> [dispatches, threads]
@property unsigned long long copied;
@property NSUInteger copies;
@property NSString *now;
@end
@implementation KXNotes
@end

static KXNotes *notes(id encoder_or_buffer) { return objc_getAssociatedObject(encoder_or_buffer, &NOTES); }

// Replaces `sel` on `cls` once, giving `make` the original to call.
static void wrap(Class cls, SEL sel, id (^make)(IMP)) {
    static NSMutableSet *done;
    @synchronized([NSProcessInfo processInfo]) {
        if (!done) done = [NSMutableSet set];
        NSString *key = [NSString stringWithFormat:@"%s %s", class_getName(cls), sel_getName(sel)];
        if ([done containsObject:key]) return;
        Method m = class_getInstanceMethod(cls, sel);
        if (!m) return;
        [done addObject:key];
        // an inherited method gets a copy on this class, so that its parent stays as it is
        IMP was = method_getImplementation(m), mine = imp_implementationWithBlock(make(was));
        if (!class_addMethod(cls, sel, mine, method_getTypeEncoding(m))) method_setImplementation(m, mine);
    }
}

static void dispatched(id encoder, MTLSize n, NSUInteger each) {
    KXNotes *k = notes(encoder);
    if (!k) return;
    NSMutableArray *row = k.kernels[k.now ?: @"?"];
    if (!row) k.kernels[k.now ?: @"?"] = row = [@[@0, @0] mutableCopy];
    row[0] = @([row[0] unsignedLongLongValue] + 1);
    row[1] = @([row[1] unsignedLongLongValue] + (unsigned long long)n.width * n.height * n.depth * each);
}

static void watch_encoder(id e, id buffer) {
    if (!e || !notes(buffer)) return;
    objc_setAssociatedObject(e, &NOTES, notes(buffer), OBJC_ASSOCIATION_RETAIN);
    Class c = object_getClass(e);
    wrap(c, @selector(setComputePipelineState:), ^id(IMP was) { return ^(id me, id p) {
        notes(me).now = objc_getAssociatedObject(p, &NAME) ?: [p label] ?: @"?";
        ((void (*)(id, SEL, id))was)(me, @selector(setComputePipelineState:), p); }; });
    wrap(c, @selector(dispatchThreads:threadsPerThreadgroup:), ^id(IMP was) { return ^(id me, MTLSize n, MTLSize g) {
        dispatched(me, n, 1);
        ((void (*)(id, SEL, MTLSize, MTLSize))was)(me, @selector(dispatchThreads:threadsPerThreadgroup:), n, g); }; });
    wrap(c, @selector(dispatchThreadgroups:threadsPerThreadgroup:), ^id(IMP was) { return ^(id me, MTLSize n, MTLSize g) {
        dispatched(me, n, g.width * g.height * g.depth);
        ((void (*)(id, SEL, MTLSize, MTLSize))was)(me, @selector(dispatchThreadgroups:threadsPerThreadgroup:), n, g); }; });
    wrap(c, @selector(dispatchThreadgroupsWithIndirectBuffer:indirectBufferOffset:threadsPerThreadgroup:), ^id(IMP was) { return ^(id me, id b, NSUInteger o, MTLSize g) {
        dispatched(me, MTLSizeMake(0, 0, 0), 0);
        ((void (*)(id, SEL, id, NSUInteger, MTLSize))was)(me, @selector(dispatchThreadgroupsWithIndirectBuffer:indirectBufferOffset:threadsPerThreadgroup:), b, o, g); }; });
    wrap(c, @selector(copyFromBuffer:sourceOffset:toBuffer:destinationOffset:size:), ^id(IMP was) { return ^(id me, id a, NSUInteger i, id b, NSUInteger j, NSUInteger n) {
        notes(me).copied += n; notes(me).copies += 1;
        ((void (*)(id, SEL, id, NSUInteger, id, NSUInteger, NSUInteger))was)(me, @selector(copyFromBuffer:sourceOffset:toBuffer:destinationOffset:size:), a, i, b, j, n); }; });
}

static void watch_buffer(id<MTLCommandBuffer> b) {
    if (!b || notes(b)) return;
    KXNotes *k = [KXNotes new];
    k.kernels = [NSMutableDictionary dictionary];
    objc_setAssociatedObject(b, &NOTES, k, OBJC_ASSOCIATION_RETAIN);
    Class c = object_getClass(b);
    wrap(c, @selector(commit), ^id(IMP was) { return ^(id<MTLCommandBuffer> me) {
        KXNotes *k = notes(me);
        double at = now();
        if (k) [me addCompletedHandler:^(id<MTLCommandBuffer> d) {
            note(@{@"t": @"buffer", @"commit": @(at), @"start": @(d.GPUStartTime), @"end": @(d.GPUEndTime), @"done": @(now()), @"kernels": k.kernels, @"copied": @(k.copied), @"copies": @(k.copies),
                   @"failed": @(d.status != MTLCommandBufferStatusCompleted)}); }];
        ((void (*)(id, SEL))was)(me, @selector(commit)); }; });
    wrap(c, @selector(waitUntilCompleted), ^id(IMP was) { return ^(id me) {
        double at = now();
        ((void (*)(id, SEL))was)(me, @selector(waitUntilCompleted));
        note(@{@"t": @"wait", @"start": @(at), @"end": @(now())}); }; });
    for (NSString *s in @[@"computeCommandEncoder", @"blitCommandEncoder"]) {
        SEL sel = NSSelectorFromString(s);
        wrap(c, sel, ^id(IMP was) { return ^id(id me) { id e = ((id (*)(id, SEL))was)(me, sel); watch_encoder(e, me); return e; }; });
    }
    for (NSString *s in @[@"computeCommandEncoderWithDescriptor:", @"blitCommandEncoderWithDescriptor:"]) {
        SEL sel = NSSelectorFromString(s);
        wrap(c, sel, ^id(IMP was) { return ^id(id me, id d) { id e = ((id (*)(id, SEL, id))was)(me, sel, d); watch_encoder(e, me); return e; }; });
    }
    wrap(c, @selector(computeCommandEncoderWithDispatchType:), ^id(IMP was) { return ^id(id me, NSUInteger t) {
        id e = ((id (*)(id, SEL, NSUInteger))was)(me, @selector(computeCommandEncoderWithDispatchType:), t); watch_encoder(e, me); return e; }; });
}

static id watch_queue(id q) {
    if (!q) return q;
    Class c = object_getClass(q);
    for (NSString *s in @[@"commandBuffer", @"commandBufferWithUnretainedReferences"]) {
        SEL sel = NSSelectorFromString(s);
        wrap(c, sel, ^id(IMP was) { return ^id(id me) { id b = ((id (*)(id, SEL))was)(me, sel); watch_buffer(b); return b; }; });
    }
    wrap(c, @selector(commandBufferWithDescriptor:), ^id(IMP was) { return ^id(id me, id d) {
        id b = ((id (*)(id, SEL, id))was)(me, @selector(commandBufferWithDescriptor:), d); watch_buffer(b); return b; }; });
    return q;
}

static void named(id p, NSString *name, double at) {
    if (!p) return;
    if (name) objc_setAssociatedObject(p, &NAME, name, OBJC_ASSOCIATION_COPY);
    note(@{@"t": @"pipeline", @"name": name ?: @"?", @"start": @(at), @"end": @(now())});
}

static void watch_device(id d) {
    Class c = object_getClass(d);
    wrap(c, @selector(newCommandQueue), ^id(IMP was) { return ^void *(id me) {
        return (__bridge_retained void *)watch_queue((__bridge_transfer id)((void *(*)(id, SEL))was)(me, @selector(newCommandQueue))); }; });
    wrap(c, @selector(newCommandQueueWithMaxCommandBufferCount:), ^id(IMP was) { return ^void *(id me, NSUInteger n) {
        return (__bridge_retained void *)watch_queue((__bridge_transfer id)((void *(*)(id, SEL, NSUInteger))was)(me, @selector(newCommandQueueWithMaxCommandBufferCount:), n)); }; });
    wrap(c, @selector(newCommandQueueWithDescriptor:), ^id(IMP was) { return ^void *(id me, id x) {
        return (__bridge_retained void *)watch_queue((__bridge_transfer id)((void *(*)(id, SEL, id))was)(me, @selector(newCommandQueueWithDescriptor:), x)); }; });
    wrap(c, @selector(newComputePipelineStateWithFunction:error:), ^id(IMP was) { return ^void *(id me, id<MTLFunction> f, NSError **e) {
        double at = now(); id p = (__bridge_transfer id)((void *(*)(id, SEL, id, NSError **))was)(me, @selector(newComputePipelineStateWithFunction:error:), f, e); named(p, f.name, at); return (__bridge_retained void *)p; }; });
    wrap(c, @selector(newComputePipelineStateWithFunction:options:reflection:error:), ^id(IMP was) { return ^void *(id me, id<MTLFunction> f, NSUInteger o, void *r, NSError **e) {
        double at = now(); id p = (__bridge_transfer id)((void *(*)(id, SEL, id, NSUInteger, void *, NSError **))was)(me, @selector(newComputePipelineStateWithFunction:options:reflection:error:), f, o, r, e);
        named(p, f.name, at); return (__bridge_retained void *)p; }; });
    wrap(c, @selector(newComputePipelineStateWithDescriptor:options:reflection:error:), ^id(IMP was) { return ^void *(id me, MTLComputePipelineDescriptor *x, NSUInteger o, void *r, NSError **e) {
        double at = now(); id p = (__bridge_transfer id)((void *(*)(id, SEL, id, NSUInteger, void *, NSError **))was)(me, @selector(newComputePipelineStateWithDescriptor:options:reflection:error:), x, o, r, e);
        named(p, x.computeFunction.name, at); return (__bridge_retained void *)p; }; });
}

// Metal hands out devices through C functions, which are interposed
static id<MTLDevice> KXCreate(void) NS_RETURNS_RETAINED;
static id<MTLDevice> KXCreate(void) {
    id<MTLDevice> d = MTLCreateSystemDefaultDevice();
    if (d) watch_device(d);
    return d;
}
static NSArray<id<MTLDevice>> *KXAll(void) NS_RETURNS_RETAINED;
static NSArray<id<MTLDevice>> *KXAll(void) {
    NSArray *all = MTLCopyAllDevices();
    for (id d in all) watch_device(d);
    return all;
}
__attribute__((used, section("__DATA,__interpose"))) static struct { const void *mine, *was; } swaps[] = {
    {(const void *)KXCreate, (const void *)MTLCreateSystemDefaultDevice}, {(const void *)KXAll, (const void *)MTLCopyAllDevices}};

static void finish(void) {
    note(@{@"t": @"exit", @"at": @(now())});
    os_unfair_lock_lock(&lock);
    if (out) fclose(out);
    out = NULL;
    os_unfair_lock_unlock(&lock);
}

__attribute__((constructor)) static void begin(void) {
    const char *folder = getenv("KX_METAL_LOG");
    if (!folder) return;
    char path[1024];
    snprintf(path, sizeof path, "%s/%d.jsonl", folder, getpid());      // every process of the program its own
    out = fopen(path, "w");
    if (!out) return;
    note(@{@"t": @"begin", @"at": @(now())});
    atexit(finish);
}
