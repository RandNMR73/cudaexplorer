// The line of the person's own Python that a thread is at, read through the interpreter's stable functions when the process has one.
#pragma once
#include <dlfcn.h>

#include <cstring>
#include <string>

template <class F> inline F find(const char* name) { return reinterpret_cast<F>(dlsym(RTLD_DEFAULT, name)); }

struct Python {      // the interpreter's stable functions, when this process has one
  int (*on)();
  int (*ensure)();
  int (*ending)();
  void* (*known)();
  void (*release)(int);
  void* (*mine)();
  void* (*interp)();
  void* (*head)(void*);
  void* (*next)(void*);
  void* (*frame)(void*);
  void* (*back)(void*);
  void* (*code)(void*);
  int (*line)(void*);
  void* (*attr)(void*, const char*);
  const char* (*text)(void*);
  void (*drop)(void*);
  void (*clear)();
  bool ok = false;
  Python() {
    on = find<int (*)()>("Py_IsInitialized");
    if (!on) return;
    ensure = find<int (*)()>("PyGILState_Ensure");
    ending = find<int (*)()>("_Py_IsFinalizing");
    if (!ending) ending = find<int (*)()>("Py_IsFinalizing");
    known = find<void* (*)()>("PyGILState_GetThisThreadState");
    release = find<void (*)(int)>("PyGILState_Release");
    mine = find<void* (*)()>("PyThreadState_Get");
    interp = find<void* (*)()>("PyInterpreterState_Main");
    head = find<void* (*)(void*)>("PyInterpreterState_ThreadHead");
    next = find<void* (*)(void*)>("PyThreadState_Next");
    frame = find<void* (*)(void*)>("PyThreadState_GetFrame");
    back = find<void* (*)(void*)>("PyFrame_GetBack");
    code = find<void* (*)(void*)>("PyFrame_GetCode");
    line = find<int (*)(void*)>("PyFrame_GetLineNumber");
    attr = find<void* (*)(void*, const char*)>("PyObject_GetAttrString");
    text = find<const char* (*)(void*)>("PyUnicode_AsUTF8");
    drop = find<void (*)(void*)>("Py_DecRef");
    clear = find<void (*)()>("PyErr_Clear");
    ok = ensure && known && release && mine && interp && head && next && frame && back && code && line && attr && text && drop && clear;
  }
};

// "file\tline\tfunction" of the innermost frame of the person's own code, not the standard library's and not an installed package's; empty when there is none.
// `borrow`: on a thread Python doesn't know, such as a framework's own, use what the main thread is doing.
inline std::string python_line(bool borrow) {
  static Python py;
  if (!py.ok || !py.on() || (py.ending && py.ending()) || (!borrow && !py.known())) return "";
  std::string found;
  int state = py.ensure();
  void* f = py.frame(py.mine());
  if (!f && borrow) {      // the main thread is the oldest one
    void* t = py.head(py.interp());
    for (void* n = t; n; n = py.next(n)) t = n;
    f = t ? py.frame(t) : nullptr;
  }
  while (f) {
    void* c = py.code(f);
    void *file = py.attr(c, "co_filename"), *name = py.attr(c, "co_name");
    const char *a = file ? py.text(file) : nullptr, *b = name ? py.text(name) : nullptr;
    if (a && b && !strstr(a, "site-packages") && !strstr(a, "/lib/python") && a[0] != '<') {
      found = std::string(a) + "\t" + std::to_string(py.line(f)) + "\t" + b;
    }
    if (file) py.drop(file);
    if (name) py.drop(name);
    py.drop(c);
    void* up = !found.empty() ? nullptr : py.back(f);
    py.drop(f);
    f = up;
  }
  py.clear();
  py.release(state);
  return found;
}
