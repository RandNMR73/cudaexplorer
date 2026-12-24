//! Your own labels for the profiler, in Rust. Copy this file into a program and write `mod perf_label;`. It needs no crate.
//!
//!     let _r = perf_label::region("request");          from here until `_r` goes out of scope (not `let _ =`, which ends at once)
//!     let _s = perf_label::step("train", i);           the same, with a number: a training step, a frame, a batch
//!     perf_label::event("cache miss");                 a moment
//!     perf_label::value("queue", n as f64);            a number that changes
//!
//! Without the profiler each one is a load and a branch.
#![allow(dead_code)]
use std::cell::RefCell;
use std::ffi::{c_char, c_int, c_void, CString};
use std::marker::PhantomData;
use std::panic::Location;
use std::sync::atomic::{AtomicPtr, Ordering};

#[repr(C)]
struct Hooks {
    version: u32,
    name: extern "C" fn(*const c_char, *const c_char, c_int) -> u32,
    begin: extern "C" fn(u32, i64),
    end: extern "C" fn(u32),
    frame: extern "C" fn(u32, i64),
    event: extern "C" fn(u32, i64),
    value: extern "C" fn(u32, f64),
}
extern "C" {
    fn dlsym(from: *mut c_void, name: *const c_char) -> *mut c_void;
}
const UNKNOWN: *mut Hooks = 1 as *mut Hooks;
static HOOKS: AtomicPtr<Hooks> = AtomicPtr::new(UNKNOWN);
thread_local!(static IDS: RefCell<Vec<(*const u8, usize, u32)>> = const { RefCell::new(Vec::new()) });
pub const NONE: i64 = i64::MIN;

#[cold]
fn find() -> *mut Hooks {
    let anywhere = if cfg!(target_os = "macos") { -2isize } else { 0 } as *mut c_void;
    let f = unsafe { dlsym(anywhere, b"perf_label_hooks\0".as_ptr().cast()) };
    let got = if f.is_null() { std::ptr::null_mut() } else { unsafe { std::mem::transmute::<*mut c_void, extern "C" fn() -> *mut Hooks>(f)() } };
    HOOKS.store(got, Ordering::Release);
    got
}
#[inline(always)]
fn hooks() -> Option<&'static Hooks> {
    let mut h = HOOKS.load(Ordering::Acquire);
    if h.is_null() {
        return None;
    }
    if h == UNKNOWN {
        h = find();
    }
    unsafe { h.as_ref() }
}
#[cold]
fn ask(h: &Hooks, name: &str, at: &Location) -> u32 {
    let (n, f) = (CString::new(name).unwrap_or_default(), CString::new(at.file()).unwrap_or_default());
    (h.name)(n.as_ptr(), f.as_ptr(), at.line() as c_int)
}
fn id(h: &Hooks, name: &'static str, at: &Location) -> u32 {
    IDS.try_with(|ids| {
        let mut ids = ids.borrow_mut();
        if let Some(x) = ids.iter().find(|x| x.0 == name.as_ptr() && x.1 == name.len()) {
            return x.2;
        }
        let i = ask(h, name, at);
        ids.push((name.as_ptr(), name.len(), i));
        i
    })
    .unwrap_or_else(|_| ask(h, name, at))
}

/// Ends the region when it is dropped, on the thread that began it.
#[must_use]
pub struct Region(u32, PhantomData<*const ()>);
impl Drop for Region {
    #[inline(always)]
    fn drop(&mut self) {
        if self.0 != 0 {
            if let Some(h) = hooks() {
                (h.end)(self.0)
            }
        }
    }
}
#[inline(always)]
#[track_caller]
pub fn region(name: &'static str) -> Region {
    step(name, NONE)
}
#[inline(always)]
#[track_caller]
pub fn step(name: &'static str, number: i64) -> Region {
    let Some(h) = hooks() else { return Region(0, PhantomData) };
    let i = id(h, name, Location::caller());
    (h.begin)(i, number);
    Region(i, PhantomData)
}
#[inline(always)]
#[track_caller]
pub fn event(name: &'static str) {
    if let Some(h) = hooks() {
        (h.event)(id(h, name, Location::caller()), NONE)
    }
}
#[inline(always)]
#[track_caller]
pub fn value(name: &'static str, number: f64) {
    if let Some(h) = hooks() {
        (h.value)(id(h, name, Location::caller()), number)
    }
}
