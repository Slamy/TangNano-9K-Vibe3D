#!/usr/bin/env python3
"""Run immediately after programming, before any other serial client."""

import argparse
import json
import math
from pathlib import Path
import struct
import time

from vibe3d import (
    BAUD,
    HELLO,
    GET_STATUS,
    encode_packet,
    decode_packet,
    initialize_serial_framing,
)


def exchange(port, opcode, sequence, timeout, clock=time.monotonic):
    packet = b"\0" + encode_packet(opcode, sequence)
    started = clock()
    written = port.write(packet)
    raw = bytearray()
    frame = bytearray()
    invalid = 0
    response = None
    other = []
    while clock() - started < timeout and response is None:
        chunk = port.read(max(1, port.in_waiting))
        raw.extend(chunk)
        for value in chunk:
            if value:
                frame.append(value)
                if len(frame) > 267:
                    frame.clear()
                    invalid += 1
            elif frame:
                try:
                    op, seq, body = decode_packet(bytes(frame))
                    if op == opcode | 128 and seq == sequence:
                        response = body
                    else:
                        other.append(dict(opcode=op, sequence=seq))
                except ValueError:
                    invalid += 1
                frame.clear()
    record = dict(
        opcode=opcode,
        sequence=sequence,
        elapsed_ms=(clock() - started) * 1000,
        tx_hex=packet.hex(),
        written=written,
        rx_bytes=len(raw),
        rx_hex=raw[:256].hex(),
        invalid_packets=invalid,
        other_packets=other,
        response_hex=None if response is None else response.hex(),
    )
    return response, record


def probe(
    port,
    timeout=2.0,
    settle=0.5,
    clock=time.monotonic,
    sleep=time.sleep,
    report=print,
):
    """Keep the first descriptor open until the explicit final reopen stage."""
    result = dict(baud=port.baudrate, exchanges=[], first_success=None)
    sequence = 0
    port.reset_input_buffer()
    port.write(b"\0")

    def hello(stage):
        nonlocal sequence
        body, row = exchange(port, HELLO, sequence, timeout, clock)
        row["stage"] = stage
        result["exchanges"].append(row)
        report(
            f"{stage}: TX {row['written']} B, RX {row['rx_bytes']} B, "
            f"{row['elapsed_ms']:.1f} ms; "
            + ("timeout" if body is None else f"HELLO {body.hex()}")
        )
        if row["rx_hex"]:
            report("  Raw RX: " + row["rx_hex"])
        # Initial retries preserve the same packet/sequence, like Client.
        success = body is not None and len(body) == 16 and body[0] == 0
        if success:
            result["first_success"] = stage
            status, record = exchange(
                port, GET_STATUS, sequence + 1, timeout, clock
            )
            record["stage"] = "status"
            result["exchanges"].append(record)
            if status is not None and len(status) == 14 and status[0] == 0:
                (
                    generation,
                    flags,
                    count,
                    predicted,
                    line,
                    measured,
                    fault,
                    errors,
                ) = struct.unpack_from("<HBBHHHBH", status, 1)
                result["status"] = dict(
                    generation=generation,
                    protocol_errors=errors,
                    deadline_error=bool(fault & 1),
                    scanline_clipped=bool(fault & 2),
                )
                report("  FPGA status: " + str(result["status"]))
        return success

    for i in range(3):
        if hello(f"first open, attempt {i + 1}"):
            return result
    # Do not discard delayed replies while waiting: record them separately.
    sleep(settle)
    waiting = port.in_waiting
    delayed = port.read(waiting) if waiting else b""
    result["idle_rx_hex"] = delayed[:256].hex()
    if delayed:
        report("RX during settling interval: " + result["idle_rx_hex"])
    sequence += 1
    if hello("same open, after settling"):
        return result
    baud = port.baudrate
    # Force a real line-coding change instead of merely assigning the same
    # cached baud. No packets are sent at the temporary rate.
    port.baudrate = 9600 if baud != 9600 else 19200
    port.baudrate = baud
    sequence += 1
    if hello("same open, after baud reconfiguration"):
        return result
    # Sipeed's FTDI-compatible bridge handles data format separately from
    # baud. A temporary stop-bit change forces SET_DATA even when Linux's
    # cached termios already says 8N1. No packets use the temporary format.
    stopbits = port.stopbits
    port.stopbits = 2 if stopbits != 2 else 1
    port.stopbits = stopbits
    sequence += 1
    if hello("same open, after data-format reconfiguration"):
        return result
    # Opening pyserial purges RX, but not TX. Test whether a stale bridge
    # transmit queue survives programming, without closing the descriptor.
    port.reset_output_buffer()
    sequence += 1
    if hello("same open, after transmit-queue purge"):
        return result
    port.close()
    port.open()
    port.reset_input_buffer()
    port.write(b"\0")
    sequence += 1
    hello("after close/reopen")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True)
    parser.add_argument("--baud", type=int, default=BAUD)
    parser.add_argument(
        "--timeout",
        type=float,
        default=2.0,
        help="timeout per HELLO (default 2 seconds)",
    )
    parser.add_argument(
        "--output", type=Path, default=Path("build/startup-probe.json")
    )
    parser.add_argument(
        "--initialize-format",
        action="store_true",
        help="apply Client framing initialization before the first HELLO",
    )
    args = parser.parse_args(argv)
    if args.baud <= 0 or not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("baud and timeout must be positive and finite")
    import serial
    from serial.tools import list_ports

    device = next(
        (p for p in list_ports.comports() if p.device == args.port), None
    )
    identity = (
        {}
        if device is None
        else dict(
            description=device.description,
            vid=device.vid,
            pid=device.pid,
            manufacturer=device.manufacturer,
            product=device.product,
        )
    )
    print("USB device:", identity)
    print(
        "This bypasses Client autoreconnect; no scenes or textures are uploaded."
    )
    with serial.Serial(
        args.port, args.baud, timeout=0.05, write_timeout=args.timeout
    ) as port:
        settings = port.get_settings()
        print("Port settings:", settings, "DTR:", port.dtr, "RTS:", port.rts)
        if args.initialize_format:
            print("Applying 8N1 data-format initialization before first HELLO")
            initialize_serial_framing(port)
        result = probe(port, args.timeout)
    result.update(
        device=identity,
        settings=settings,
        initial_framing_applied=args.initialize_format,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print("First successful stage:", result["first_success"] or "none")
    print("Saved:", args.output)
    return 0 if result["first_success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
