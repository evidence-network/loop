"""A LAB_PORT_BASE for lab.sh tests, whose ports no other test can take meanwhile (tests run beside each other)."""

import random
import socket

# Every port lab.sh derives from the base: API +1..4, console +11..14, QUIC +21..24, witness +30, relay +40.
OFFSETS = (1, 2, 3, 4, 11, 12, 13, 14, 21, 22, 23, 24, 30, 40)


def hold_ports(test):
    """(base, {offset: socket}): each port is bound and not listening until `test` ends, so lab.sh's `ss -l` reads it
    free. A test serves on one by calling listen() on its socket; on Linux a child server with SO_REUSEADDR
    (http.server sets it) can bind it too."""
    for _ in range(200):
        # Below the ephemeral range, so an outgoing connection does not take one either.
        base = random.randrange(10000, 32000)
        held = {}
        try:
            for off in OFFSETS:
                held[off] = socket.socket()
                # No SO_REUSEADDR yet: the bind fails on a port anyone holds, this helper in another test included.
                held[off].bind(("127.0.0.1", base + off))
                held[off].setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        except OSError:
            for s in held.values():
                s.close()
            continue
        for s in held.values():
            test.addCleanup(s.close)
        return base, held
    raise RuntimeError("no free port base in 200 tries")
