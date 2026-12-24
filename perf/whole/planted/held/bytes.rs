// Counts the lines of a file, reading it one byte at a time.
use std::fs::File;
use std::io::{Read, Write};
fn main() {
    let path = std::env::temp_dir().join(format!("perf-bytes-{}", std::process::id()));
    File::create(&path).unwrap().write_all("some words on a line\n".repeat(110_000).as_bytes()).unwrap();
    let mut f = File::open(&path).unwrap();
    std::fs::remove_file(&path).unwrap();
    let mut b = [0u8; 1];
    let mut lines = 0;
    while f.read(&mut b).unwrap() == 1 {
        lines += (b[0] == b'\n') as u32;
    }
    println!("{lines}");
}
