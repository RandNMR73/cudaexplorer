"""A server nobody asks anything: it stands in accept the whole time."""
import signal
import socket

s = socket.create_server(("127.0.0.1", 0))
signal.alarm(8)
s.accept()
