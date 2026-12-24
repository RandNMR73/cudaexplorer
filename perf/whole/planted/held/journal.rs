// Saves every small note in a file of its own and makes sure each one is on the disk.
use std::fs::{self, File};
use std::io::Write;
fn main() {
    let dir = std::env::temp_dir().join(format!("perf-journal-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    for i in 0..90 {
        let path = dir.join(format!("{i}.txt"));
        let mut f = File::create(&path).unwrap();
        writeln!(f, "note {i}").unwrap();
        f.sync_all().unwrap();
        fs::remove_file(&path).unwrap();
    }
    fs::remove_dir(&dir).unwrap();
    println!("90");
}
