"""Frame pacing shared by the serial demos."""

from pathlib import Path


def uses_ack_pacing(fps, stream, pacing="auto"):
    # A streamed ACK follows a VBlank commit and already limits updates to
    # refresh. A second 60 Hz timer can drift past the next submission window.
    return pacing == "auto" and stream and fps >= 60


def usb_latency_timer(port, sysfs_root=Path("/sys/bus/usb-serial/devices")):
    """Read a Linux USB serial latency timer, including /dev/serial aliases.

    Other drivers/platforms may have no timer. This never changes the device
    or driver settings; writing the sysfs attribute normally requires root.
    """
    if not port:
        return None
    try:
        value = int(
            (Path(sysfs_root) / Path(port).resolve().name / "latency_timer")
            .read_text()
            .strip()
        )
        return value if 1 <= value <= 255 else None
    except (OSError, ValueError):
        return None
