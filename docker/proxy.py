"""The only way out during image builds: passes HTTPS on to GitHub, PyPI and its file host, refuses every other host, and prints each host asked for."""
import select
import socket
import socketserver

ALLOWED = ("pypi.org", "pythonhosted.org", "github.com", "githubusercontent.com")


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        first = self.rfile.readline(65536).decode("latin-1").split()
        while self.rfile.readline(65536) not in (b"\r\n", b"\n", b""):
            pass
        if len(first) < 2:
            return
        host, _, port = first[1].removeprefix("http://").split("/")[0].rpartition(":") if ":" in first[1].removeprefix("http://").split("/")[0] else (first[1].removeprefix("http://").split("/")[0], "", "80")
        if first[0] != "CONNECT" or port != "443" or not any(host == a or host.endswith("." + a) for a in ALLOWED):
            print("DENY", host, port, flush=True)
            self.wfile.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            return
        try:
            far = socket.create_connection((host, 443), 30)
        except OSError as e:
            print("FAIL", host, e, flush=True)
            self.wfile.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            return
        print("OK", host, flush=True)
        self.wfile.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
        near = self.connection
        with far:
            while True:
                ready = select.select([near, far], [], [], 300)[0]
                if not ready:
                    return
                for s in ready:
                    data = s.recv(262144)
                    if not data:
                        return
                    (far if s is near else near).sendall(data)


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = daemon_threads = True
    request_queue_size = 256


Server(("0.0.0.0", 8899), Handler).serve_forever()
