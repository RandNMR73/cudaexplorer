// Five readers share a table. A writer holds it for 15 ms, 20 times.
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::RwLock;
use std::time::Duration;

static TABLE: RwLock<u64> = RwLock::new(0);
static DONE: AtomicBool = AtomicBool::new(false);

fn main() {
    std::thread::scope(|s| {
        for _ in 0..5 {
            s.spawn(|| {
                while !DONE.load(Ordering::Relaxed) {
                    let seen = *TABLE.read().unwrap();
                    std::hint::black_box(seen);
                    std::thread::sleep(Duration::from_micros(500));
                }
            });
        }
        for _ in 0..20 {
            {
                let mut t = TABLE.write().unwrap();
                *t += 1;
                std::thread::sleep(Duration::from_millis(15));
            }
            std::thread::sleep(Duration::from_millis(10));
        }
        DONE.store(true, Ordering::Relaxed);
    });
}
