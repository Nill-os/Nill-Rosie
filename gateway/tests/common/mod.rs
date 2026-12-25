use std::net::SocketAddr;
use std::time::Duration;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::TcpStream;
use tokio::time::timeout;

pub const LIMIT: Duration = Duration::from_secs(20);

pub struct Answer {
    pub status: u16,
    pub head: String,
    pub body: Vec<u8>,
}

impl Answer {
    pub fn header(&self, name: &str) -> Option<&str> {
        self.head
            .lines()
            .skip(1)
            .filter_map(|l| l.split_once(':'))
            .find(|(k, _)| k.eq_ignore_ascii_case(name))
            .map(|(_, v)| v.trim())
    }

    pub fn text(&self) -> String {
        String::from_utf8_lossy(&self.body).into_owned()
    }
}

pub async fn read_head(s: &mut TcpStream) -> String {
    let mut head = Vec::new();
    while !head.ends_with(b"\r\n\r\n") {
        head.push(timeout(LIMIT, s.read_u8()).await.expect("no answer in time").expect("closed early"));
    }
    String::from_utf8(head).unwrap()
}

pub async fn send(addr: SocketAddr, raw: &str) -> TcpStream {
    let mut s = TcpStream::connect(addr).await.unwrap();
    s.write_all(raw.as_bytes()).await.unwrap();
    s
}

pub async fn ask(addr: SocketAddr, line: &str, headers: &[(&str, &str)]) -> Answer {
    let mut raw = format!("{line} HTTP/1.1\r\nConnection: close\r\n");
    if !headers.iter().any(|(k, _)| k.eq_ignore_ascii_case("host")) {
        raw += &format!("Host: {addr}\r\n");
    }
    for (k, v) in headers {
        raw += &format!("{k}: {v}\r\n");
    }
    let mut s = send(addr, &(raw + "\r\n")).await;
    let head = read_head(&mut s).await;
    let mut body = Vec::new();
    timeout(LIMIT, s.read_to_end(&mut body)).await.expect("body did not end").unwrap();
    let status = head.split(' ').nth(1).unwrap().parse().unwrap();
    Answer { status, head, body }
}
