// Six threads do all of their work under one lock.
use std::sync::Mutex;

static TOTAL: Mutex<f64> = Mutex::new(0.0);

fn work(n: u32) -> f64 {
    let mut x = 1.0f64;
    for i in 0..n {
        x = x * 1.0000001 + std::hint::black_box(i) as f64;
    }
    x
}
fn main() {
    std::thread::scope(|s| {
        for _ in 0..6 {
            s.spawn(|| {
                for _ in 0..2000 {
                    let mut total = TOTAL.lock().unwrap();
                    *total += work(60_000);
                }
            });
        }
    });
    println!("{}", TOTAL.lock().unwrap());
}
