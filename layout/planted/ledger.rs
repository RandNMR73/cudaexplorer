// Entries of a ledger, picked in no order; each visit needs all of one.
#[derive(Clone)]
struct Entry { from: u64, to: u64, amount: f64, fee: f64, day: u32, kind: u32 }
fn main() {
    let ledger: Vec<Entry> = (0..700_000u64).map(|i| Entry { from: i % 977, to: i % 1009, amount: (i % 500) as f64, fee: 0.5, day: (i % 365) as u32, kind: (i % 4) as u32 }).collect();
    let (mut at, mut sum) = (5u64, 0.0);
    for _ in 0..1_200_000 {
        at = at.wrapping_mul(6364136223846793005).wrapping_add(1442695040888963407);
        let e = &ledger[(at >> 33) as usize % ledger.len()];
        sum += (e.amount - e.fee) * (e.from + e.to) as f64 + (e.day * e.kind) as f64;
    }
    println!("{}", sum);
}
