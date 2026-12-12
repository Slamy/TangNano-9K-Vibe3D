#!/usr/bin/env python3
"""Vibe3D UART protocol and projected-triangle client. No serial dependency at import."""
from __future__ import annotations
import binascii
from dataclasses import dataclass
import math
import struct
import time

VERSION = 1
BAUD = 1_000_000
HELLO, GET_STATUS = 0x01, 0x02
BEGIN_SCENE, DRAW_TRIANGLES, PRESENT, ABORT_SCENE, WRITE_TEXTURE = 0x10, 0x11, 0x12, 0x13, 0x20
STATUS_NAMES = {1: 'unknown command', 2: 'invalid payload', 3: 'no usable staged scene',
                4: 'triangle capacity exceeded', 5: 'invalid vertex or arithmetic overflow',
                6: 'scanline rendering budget exceeded'}


def cobs_encode(data: bytes) -> bytes:
    out = bytearray([0])
    start, code = 0, 1
    for value in data:
        if value == 0:
            out[start] = code
            start = len(out)
            out.append(0)
            code = 1
        else:
            out.append(value)
            code += 1
            if code == 255:
                out[start] = code
                start = len(out)
                out.append(0)
                code = 1
    out[start] = code
    return bytes(out)


def cobs_decode(data: bytes) -> bytes:
    out = bytearray()
    position = 0
    while position < len(data):
        code = data[position]
        if not code or position + code > len(data):
            raise ValueError('invalid COBS packet')
        position += 1
        out.extend(data[position:position + code - 1])
        position += code - 1
        if code != 255 and position < len(data):
            out.append(0)
    return bytes(out)


def encode_packet(opcode: int, sequence: int, payload: bytes = b'') -> bytes:
    if len(payload) > 256:
        raise ValueError('payload exceeds 256 bytes')
    raw = struct.pack('<BBHH', VERSION, opcode, sequence, len(payload)) + payload
    return cobs_encode(raw + struct.pack('<H', binascii.crc_hqx(raw, 0xffff))) + b'\0'


def decode_packet(packet: bytes) -> tuple[int, int, bytes]:
    raw = cobs_decode(packet[:-1] if packet.endswith(b'\0') else packet)
    if len(raw) < 8:
        raise ValueError('short packet')
    version, opcode, sequence, length = struct.unpack_from('<BBHH', raw)
    if version != VERSION or length > 256 or len(raw) != length + 8:
        raise ValueError('invalid header')
    if binascii.crc_hqx(raw[:-2], 0xffff) != struct.unpack_from('<H', raw, len(raw)-2)[0]:
        raise ValueError('CRC mismatch')
    return opcode, sequence, raw[6:-2]


class DeviceError(RuntimeError):
    def __init__(self, status: int, payload: bytes):
        self.status, self.payload = status, payload
        message = STATUS_NAMES.get(status, f'device error {status}')
        if status == 6 and len(payload) >= 5:
            self.cycles, self.line = struct.unpack_from('<HH', payload, 1)
            message += f': {self.cycles} clocks at line {self.line} (limit <1800)'
        super().__init__(message)


@dataclass(frozen=True)
class Vertex:
    x: float
    y: float
    inv_z: float
    u: float
    v: float


@dataclass(frozen=True)
class Triangle:
    vertices: tuple[Vertex, Vertex, Vertex]
    texture: int = 0


def pack_triangles(triangles: list[Triangle]) -> list[bytes]:
    if len(triangles) > 64:
        raise ValueError('at most 64 triangles after clipping')
    if not triangles:
        return []
    vertices = [v for t in triangles for v in t.vertices]
    if any(not all(math.isfinite(a) for a in (v.x,v.y,v.inv_z,v.u,v.v)) or v.inv_z <= 0 for v in vertices):
        raise ValueError('vertices must be finite with positive inverse depth')
    scale = min(262144., 262143. / max(v.inv_z for v in vertices))
    # Projected edge-on faces can have representable vertices but Q30 plane
    # gradients larger than signed 32 bits. All three homogeneous attributes
    # may share a smaller scale without changing perspective or depth order.
    for _ in range(32):
        records = []
        overflow = False
        peak_gradient = 0
        for triangle in triangles:
            if triangle.texture not in range(3):
                raise ValueError('texture must be 0, 1 or 2')
            points = []
            for v in triangle.vertices:
                x, y = round(v.x*16), round(v.y*16)
                q = round(v.inv_z*scale)
                if not (0 <= x <= 11520 and 0 <= y <= 7680):
                    raise ValueError('clip vertices to the viewport before submission')
                if not 4 <= q <= 262143:
                    raise ValueError('scene depth/gradient range exceeds supported fixed-point precision')
                points.append((x,y,q,round(max(0.,min(1.,v.u))*q),round(max(0.,min(1.,v.v))*q)))
            dx1,dy1=points[1][0]-points[0][0],points[1][1]-points[0][1]
            dx2,dy2=points[2][0]-points[0][0],points[2][1]-points[0][1]
            area=dx1*dy2-dx2*dy1
            if area<0:
                points[1],points[2]=points[2],points[1]
                dx1,dx2,dy1,dy2=dx2,dx1,dy2,dy1
                area=-area
            if area>=16:
                for attribute in range(2,5):
                    da1=points[1][attribute]-points[0][attribute]
                    da2=points[2][attribute]-points[0][attribute]
                    for numerator in (da1*dy2-da2*dy1,dx1*da2-dx2*da1):
                        gradient=((abs(numerator)<<16)//area)*(-1 if numerator<0 else 1)
                        peak_gradient=max(peak_gradient,abs(gradient))
                        overflow |= not -(1<<31)<=gradient<(1<<31)
            records.append(struct.pack('<BB', triangle.texture, 0) + b''.join(struct.pack('<hhIII',*p) for p in points))
        if not overflow:
            return records
        # Keep a margin for the rounding changes caused by requantization.
        # Repack the ENTIRE scene so depth values remain comparable.
        scale*=min(.9,.98*((1<<31)-1)/peak_gradient)
    raise ValueError('scene gradients cannot be represented at supported fixed-point precision')


class Client:
    def __init__(self, port: str | None = None, baud: int = BAUD, timeout: float = 2., retries: int = 3):
        import serial
        if port is None:
            from serial.tools import list_ports
            candidates = [p.device for p in list_ports.comports()
                          if p.vid in (0x0403,0x42bf) or any(s in (p.description or '').lower() for s in ('sipeed','bl702','tang'))]
            if len(candidates) != 1:
                raise ValueError('specify --port; candidates: ' + ', '.join(p.device for p in list_ports.comports()))
            port = candidates[0]
        self.serial = serial.Serial(port, baud, timeout=0.05, write_timeout=timeout)
        self.timeout, self.retries, self.sequence = timeout, retries, 0
        self.serial.reset_input_buffer()
        self.serial.write(b'\0')
        try:
            info = self.command(HELLO)
            if len(info) != 16 or info[1:4] != bytes([1,64,3]):
                raise ValueError('unsupported FPGA capabilities')
            self.capabilities = dict(zip(('width','height','baud','line_limit','line_clocks'),
                                        struct.unpack_from('<HHIHH',info,4)))
        except BaseException:
            self.close()
            raise

    def close(self):
        self.serial.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def command(self, opcode: int, payload: bytes = b'') -> bytes:
        sequence = self.sequence
        self.sequence = (sequence+1)&0xffff
        packet = encode_packet(opcode, sequence, payload)
        buffer = bytearray()
        for _ in range(self.retries):
            buffer.clear()
            self.serial.write(b'\0'+packet)
            deadline = time.monotonic() + self.timeout
            while time.monotonic() < deadline:
                value = self.serial.read(1)
                if not value:
                    continue
                if value != b'\0':
                    buffer.extend(value)
                    if len(buffer) > 267:
                        buffer.clear()
                    continue
                try:
                    response_op, response_seq, result = decode_packet(bytes(buffer))
                except ValueError:
                    buffer.clear()
                    continue
                buffer.clear()
                if response_op != opcode|0x80 or response_seq != sequence or not result:
                    continue
                if result[0]:
                    raise DeviceError(result[0], result)
                return result
        raise TimeoutError(f'no response to command 0x{opcode:02x} on {self.serial.port}')

    def upload_texture(self, slot: int, rgb565: bytes):
        if slot not in range(3) or len(rgb565) != 8192:
            raise ValueError('texture must be slot 0..2 and exactly 8192 RGB565 bytes')
        for offset in range(0,4096,126):
            data = rgb565[offset*2:min(offset+126,4096)*2]
            self.command(WRITE_TEXTURE,struct.pack('<BHB',slot,offset,len(data)//2)+data)

    def present(self, triangles: list[Triangle], background: int = 0) -> dict:
        records = pack_triangles(triangles)
        self.command(BEGIN_SCENE,struct.pack('<H',background))
        for i in range(0,len(records),5):
            self.command(DRAW_TRIANGLES,b''.join(records[i:i+5]))
        result = self.command(PRESENT)
        generation, cycles, line = struct.unpack_from('<HHH',result,1)
        return dict(generation=generation, cycles=cycles, busiest_line=line)

    def clear(self, background: int = 0):
        return self.present([], background)

    def status(self) -> dict:
        result = self.command(GET_STATUS)
        generation, flags, count, predicted, line, measured, fault, errors = struct.unpack_from('<HBBHHHBH',result,1)
        return dict(generation=generation, flags=flags, staged_triangles=count,
                    predicted_max=predicted,busiest_line=line,measured_max=measured,
                    deadline_error=bool(fault),protocol_errors=errors)


def image_texture(path: str) -> bytes:
    from PIL import Image
    image = Image.open(path).convert('RGB').resize((64,64),Image.Resampling.NEAREST)
    return b''.join(struct.pack('<H',((r>>3)<<11)|((g>>2)<<5)|(b>>3)) for r,g,b in image.getdata())
