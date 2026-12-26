#!/usr/bin/env python3
"""Probe BL702 experimental baud requests against the 4 Mbaud bitstream."""

import argparse
import time
from vibe3d import (
    HELLO,
    GET_STATUS,
    decode_packet,
    encode_packet,
    initialize_serial_framing,
)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--port", required=True)
    p.add_argument("--timeout", type=float, default=0.35)
    p.add_argument("--start", type=int, default=10380)
    p.add_argument("--end", type=int, default=10420)
    a = p.parse_args()
    if not (10000 < a.start <= a.end <= 12000 and 0 < a.timeout <= 5):
        p.error("invalid range or timeout")
    import serial

    rates = sorted(
        range(a.start, a.end + 1), key=lambda x: (abs(x - 10400), x)
    )
    with serial.Serial(
        a.port, rates[0], timeout=0.02, write_timeout=2
    ) as port:
        print(
            "Probing the experimental 4 Mbaud bitstream; HELLO requests only."
        )
        print(
            "A failed attempt may increment the FPGA protocol-error counter."
        )
        for seq, request in enumerate(rates):
            port.baudrate = request
            initialize_serial_framing(port)
            port.reset_input_buffer()
            port.write(b"\0" + encode_packet(HELLO, seq))
            end = time.monotonic() + a.timeout
            packet = bytearray()
            raw = bytearray()
            while time.monotonic() < end:
                chunk = port.read(max(1, port.in_waiting))
                raw.extend(chunk)
                for value in chunk:
                    if value:
                        packet.append(value)
                    elif packet:
                        try:
                            op, reply_seq, body = decode_packet(bytes(packet))
                        except ValueError:
                            packet.clear()
                            continue
                        packet.clear()
                        if (
                            op == HELLO | 128
                            and reply_seq == seq
                            and len(body) == 16
                            and body[0] == 0
                        ):
                            import struct

                            baud = struct.unpack_from("<I", body, 8)[0]
                            print(
                                f"SUCCESS: host request {request}; FPGA HELLO baud {baud}; reply {body.hex()}"
                            )
                            return 0
            print(
                f"host request {request}: {len(raw)} RX bytes"
                + (f" ({raw[:24].hex()})" if raw else ""),
                flush=True,
            )
    print(
        "No valid HELLO; restore the normal bitstream with make program if needed."
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
