// Healthy: the main thread computes; another one asks a slow server whether it is still there, and nobody waits for it.
use std::io::{Read, Write};
use std::net::TcpStream;
fn main() {
    let port = std::env::args().nth(1).unwrap();
    std::thread::spawn(move || {
        let mut s = TcpStream::connect(format!("127.0.0.1:{port}")).unwrap();
        let mut buf = [0u8; 1024];
        loop {
            s.write_all(b"GET /wait/250 HTTP/1.1\r\nHost: x\r\n\r\n").unwrap();
            if s.read(&mut buf).unwrap() == 0 { break; }
        }
    });
    let mut x = 88172645463325252u64;
    let mut n = 0u64;
    for _ in 0..900_000_000u64 {
        x ^= x << 13;
        x ^= x >> 7;
        x ^= x << 17;
        n += x & 1;
    }
    println!("{n}");
}
