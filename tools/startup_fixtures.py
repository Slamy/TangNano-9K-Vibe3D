"""Known UART HELLO requests/replies for the power-on integration test."""

from pathlib import Path
from vibe3d import HELLO, RENDER_WIDTH, BAUD, encode_packet
import struct

out = Path("build")
out.mkdir(exist_ok=True)
hello = bytes((0, 1, 80, 1)) + struct.pack(
    "<HHIHH", RENDER_WIDTH, 480, BAUD, 1960, 2000
)
for name, data in (
    (
        "startup-requests",
        b"".join(b"\0" + encode_packet(HELLO, i) for i in range(3)),
    ),
    (
        "startup-responses",
        b"".join(encode_packet(HELLO | 128, i, hello) for i in range(3)),
    ),
):
    (out / f"{name}.hex").write_text("".join(f"{b:02x}\n" for b in data))
