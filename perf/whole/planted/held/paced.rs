// Handles 45 items and rests a fixed time after each.
use std::{thread, time::Duration};
fn main() {
    let mut x = 1u64;
    for i in 0..45u64 {
        for k in 0..200_000u64 {
            x = x.wrapping_mul(6364136223846793005).wrapping_add(k ^ i);
        }
        thread::sleep(Duration::from_millis(20));
    }
    println!("{x}");
}
