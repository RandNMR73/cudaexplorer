"""The other side for the planted programs, on 127.0.0.1 only, with every delay under our control.

    python3 server.py PORTS_FILE      writes "HTTP SLOW_ACCEPT DNS" port numbers there, then serves until it is stopped

HTTP: GET /wait/MS answers after MS milliseconds; GET /tail/N/MS answers at once, except every Nth request, after MS.
SLOW_ACCEPT: the same, but says nothing on a new connection until 15 ms have passed. DNS: any name is 127.0.0.1, after 120 ms.
"""
import os
import socket
import socketserver
import sys
import threading
import time

seen = [0]
lock = threading.Lock()


class Http(socketserver.StreamRequestHandler):
    greet = 0.0

    def handle(self):
        self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        if self.greet:
            time.sleep(self.greet)
        while True:
            first = self.rfile.readline().decode("latin-1").split()
            if len(first) < 2:
                return
            keep = True
            while True:
                h = self.rfile.readline().strip().lower()
                if not h:
                    break
                if h == b"connection: close":
                    keep = False
            p = first[1].strip("/").split("/")
            if p[0] == "wait":
                time.sleep(float(p[1]) / 1000)
            elif p[0] == "tail":
                with lock:
                    seen[0] += 1
                    slow = seen[0] % int(p[1]) == 0
                if slow:
                    time.sleep(float(p[2]) / 1000)
            body = b'{"ok": true}\n'
            self.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\n%s\r\n%s"
                             % (len(body), b"" if keep else b"Connection: close\r\n", body))
            if not keep:
                return


class Slow(Http):
    greet = 0.015


class Dns(socketserver.BaseRequestHandler):
    def handle(self):
        ask, sock = self.request
        end = 12
        while ask[end]:
            end += ask[end] + 1
        question = ask[12:end + 5]
        time.sleep(0.12)
        sock.sendto(ask[:2] + b"\x81\x80\0\1\0\1\0\0\0\0" + question + b"\xc0\x0c\0\1\0\1\0\0\0\1\0\4\x7f\0\0\1", self.client_address)


class Tcp(socketserver.ThreadingTCPServer):
    allow_reuse_address = daemon_threads = True
    request_queue_size = 128


class Udp(socketserver.ThreadingUDPServer):
    daemon_threads = True


def main():
    servers = [Tcp(("127.0.0.1", 0), Http), Tcp(("127.0.0.1", 0), Slow), Udp(("127.0.0.1", 0), Dns)]
    for s in servers:
        threading.Thread(target=s.serve_forever, daemon=True).start()
    with open(sys.argv[1] + ".new", "w") as f:
        f.write(" ".join(str(s.server_address[1]) for s in servers))
    os.replace(sys.argv[1] + ".new", sys.argv[1])
    up = os.getppid()
    while os.getppid() == up:       # ends with whoever started it
        time.sleep(0.5)


main()
