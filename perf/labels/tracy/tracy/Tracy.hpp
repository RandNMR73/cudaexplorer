// Reads the labels of a program that uses Tracy, without Tracy. Its zones are compiled into the program, so nothing outside can listen to them. Build the program once
// more with this folder before Tracy's own (-I perf/labels/tracy) and the same lines speak to this profiler. Names, frames, plots and messages are kept; colours, zone
// texts, images, memory and GPU zones are not. Tracy's own server gets nothing from such a build.
#pragma once
#include "../../perf_label.h"
#define TracyNoop
#define ZoneScoped PERF_SCOPE(__func__)
#define ZoneScopedN(x) PERF_SCOPE(x)
#define ZoneScopedC(x) PERF_SCOPE(__func__)
#define ZoneScopedNC(x, y) PERF_SCOPE(x)
#define ZoneScopedS(x) PERF_SCOPE(__func__)
#define ZoneScopedNS(x, y) PERF_SCOPE(x)
#define ZoneNamed(v, on) PERF_SCOPE(__func__)
#define ZoneNamedN(v, x, on) PERF_SCOPE(x)
#define ZoneNamedC(v, c, on) PERF_SCOPE(__func__)
#define ZoneNamedNC(v, x, c, on) PERF_SCOPE(x)
#define ZoneText(x, y)
#define ZoneTextF(x, ...)
#define ZoneName(x, y)
#define ZoneNameF(x, ...)
#define ZoneColor(x)
#define ZoneValue(x)
#define ZoneIsActive false
#define FrameMark PERF_FRAME("frame")
#define FrameMarkNamed(x) PERF_FRAME(x)
#define FrameMarkStart(x) PERF_BEGIN(x)
#define FrameMarkEnd(x) PERF_END(x)
#define FrameImage(x, y, z, w, a)
#define TracyLockable(type, name) type name
#define TracyLockableN(type, name, said) type name
#define TracySharedLockable(type, name) type name
#define TracySharedLockableN(type, name, said) type name
#define LockableBase(type) type
#define SharedLockableBase(type) type
#define LockMark(x) (void)x
#define LockableName(x, y, z)
#define TracyPlot(x, y) PERF_VALUE(x, y)
#define TracyPlotConfig(x, y, z, w, a)
#define TracyMessage(x, y) PERF_EVENT("message")
#define TracyMessageL(x) PERF_EVENT(x)
#define TracyMessageC(x, y, z) PERF_EVENT("message")
#define TracyMessageLC(x, y) PERF_EVENT(x)
#define TracyAppInfo(x, y)
#define TracyAlloc(x, y)
#define TracyFree(x)
#define TracyAllocN(x, y, z)
#define TracyFreeN(x, y)
#define TracySecureAlloc(x, y)
#define TracySecureFree(x)
#define TracyIsConnected true
#define TracySetProgramName(x)
#define TracyFiberEnter(x)
#define TracyFiberLeave
