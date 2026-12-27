"""Starts a program with no network but its own loopback: unshare --net python3 offline.py PROGRAM ARGUMENT..."""

import fcntl
import os
import socket
import struct
import sys

SIOCGIFFLAGS, SIOCSIFFLAGS, IFF_UP = 0x8913, 0x8914, 1


def main(argv: list[str]) -> None:
    # Without this check a mistake in the call would give a program the real network.
    if [name for _, name in socket.if_nameindex()] != ["lo"]:
        sys.exit("offline: this is not an empty network namespace")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        name = struct.pack("16sH22x", b"lo", 0)
        flags = struct.unpack("16sH22x", fcntl.ioctl(s, SIOCGIFFLAGS, name))[1]
        fcntl.ioctl(s, SIOCSIFFLAGS, struct.pack("16sH22x", b"lo", flags | IFF_UP))
    os.execvp(argv[0], argv)  # noqa: S606


if __name__ == "__main__":
    main(sys.argv[1:])
