// 100 quick questions; one of them happens to take a second.
use std::io::{Read, Write};
use std::net::TcpStream;
fn main() {
    let port = std::env::args().nth(1).unwrap();
    let mut s = TcpStream::connect(format!("127.0.0.1:{port}")).unwrap();
    s.set_nodelay(true).unwrap();
    let mut buf = [0u8; 4096];
    let mut n = 0;
    for _ in 0..100 {
        s.write_all(b"GET /tail/100/1000 HTTP/1.1\r\nHost: x\r\n\r\n").unwrap();
        n += s.read(&mut buf).unwrap();
    }
    println!("{n}");
}
