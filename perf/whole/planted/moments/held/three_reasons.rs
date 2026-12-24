// 2,400 queries. One in 200 waits 8 ms for a lock its helper holds, one in 240 sorts a big list, one in 300 sleeps 9 ms.
#[path = "../../../../labels/perf_label.rs"]
mod perf_label;
use std::sync::mpsc::channel;
use std::sync::Mutex;
use std::time::Duration;

static CACHE: Mutex<u64> = Mutex::new(0);

#[inline(never)]
fn lookup(n: u32) -> f64 {
    let mut x = 1.0f64;
    for i in 0..n {
        x = x * 1.0000001 + std::hint::black_box(i) as f64;
    }
    x
}
#[inline(never)]
fn sort_everything(n: u64) -> u64 {
    let mut v: Vec<u64> = (0..n).map(|i| i.wrapping_mul(0x9E3779B97F4A7C15) >> 7).collect();
    v.sort_unstable();
    v[(n / 2) as usize]
}
fn main() {
    let (ask, asked) = channel::<()>();
    let (tell, told) = channel::<()>();
    let helper = std::thread::spawn(move || {
        while asked.recv().is_ok() {
            let mut c = CACHE.lock().unwrap();
            *c += 1;
            tell.send(()).unwrap();
            std::thread::sleep(Duration::from_millis(8));
        }
    });
    let mut total = 0.0;
    for i in 0..2400u32 {
        let blocked = i % 200 == 30;
        if blocked {
            ask.send(()).unwrap();
            told.recv().unwrap();
        }
        let _r = perf_label::region("query");
        total += lookup(60_000);
        if blocked {
            total += *CACHE.lock().unwrap() as f64;
        }
        if i % 240 == 100 {
            total += sort_everything(700_000) as f64;
        }
        if i % 300 == 200 {
            std::thread::sleep(Duration::from_millis(9));
        }
    }
    drop(ask);
    helper.join().unwrap();
    println!("{total}");
}
