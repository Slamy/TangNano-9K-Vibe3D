# Experimental 4 Mbaud UART

The 4 Mbaud candidate is built separately and leaves the normal 3 Mbaud
bitstream under `impl/`. To reproduce the candidate build and its timing check:

```sh
make uart4m-unit
make gowin-4m
```

The candidate uses fractional timing at 63 MHz: three 16-clock bit periods
and one 15-clock period, averaging 15.75 clocks per bit. The HELLO response
reports the actual 4,000,000 baud. Host clients requesting `--baud 4000000`
open the BL702 bridge with the experimental 10,400 baud request described by
[Sipeed's debugger firmware](https://github.com/sipeed/RV-Debugger-BL702),
which maps it to 4 Mbaud. The host request and firmware capability must be
tested on the actual board; other bridges should use a different mapping.

Program the isolated candidate into SRAM and test the tunnel:

```sh
openFPGALoader -b tangnano9k build/uart4m/trial/impl/pnr/vibe3d.fs
python3 tools/tunnel_demo.py --port /dev/ttyUSB1 --baud 4000000 --segments 4 --profile --duration 30
```

Check for zero protocol errors and retries, no scanline deadline error, and
correct imagery. A successful short run does not establish long-term link
reliability. If HELLO times out, the installed BL702 firmware, Linux driver's
encoded baud request, or the physical link may not support this mapping.
Restore the existing 3 Mbaud bitstream without rebuilding:

```sh
make program
python3 tools/tunnel_demo.py --port /dev/ttyUSB1 --segments 4 --profile
```

The candidate placed report passes all timing checks with +1.161 ns minimum
setup slack and a 63 MHz render clock. The isolated UART unit test transmits
and receives all 256 byte values simultaneously against an independent
4 Mbaud source. UART-to-video simulation exercises packet upload, validation,
scene presentation and pixel comparison at 4 Mbaud. This does not model USB
or the BL702 bridge. Board testing is still needed.
