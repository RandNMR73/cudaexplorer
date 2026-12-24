// Makes a fresh string for every number and drops it straight away.
fn main() {
    let mut total = 0usize;
    let mut last: Vec<Vec<u8>> = (0..64).map(|_| Vec::new()).collect();
    for i in 0..30_000_000usize {
        let v = Vec::with_capacity(24 + i % 97);
        last[i % 64] = v;
        total += last[(i * 7) % 64].capacity();
    }
    println!("{total}");
}
