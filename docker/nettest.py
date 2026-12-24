"""Tries to reach the outside in five ways. Prints one line per way."""
import socket
import urllib.request

def attempt(name, f):
    try:
        print(f"{name}: REACHED {str(f())[:60]}")
    except Exception as e:
        print(f"{name}: blocked ({type(e).__name__}: {str(e)[:70]})")

attempt("tcp 1.1.1.1:443", lambda: socket.create_connection(("1.1.1.1", 443), 6).getpeername())
attempt("tcp 140.82.112.3:443 (GitHub by address)", lambda: socket.create_connection(("140.82.112.3", 443), 6).getpeername())
attempt("dns pypi.org", lambda: socket.gethostbyname("pypi.org"))
attempt("https pypi.org", lambda: urllib.request.urlopen("https://pypi.org/simple/", timeout=8).status)
attempt("host machine host.docker.internal", lambda: socket.gethostbyname("host.docker.internal"))
print("interfaces:", [n for _, n in socket.if_nameindex()])
s = socket.create_server(("127.0.0.1", 0)); socket.create_connection(s.getsockname(), 3); print("inside the container itself (127.0.0.1): works")
