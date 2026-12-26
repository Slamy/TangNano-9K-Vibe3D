"""Capture continuously streamed tunnel scenes from Verilated video scanout."""

from pathlib import Path
import subprocess
import tempfile

from frame_codec import transfer_payload
from vibe3d import (
    FRAME_STREAM,
    GET_FEATURES,
    GET_STATUS,
    WRITE_TEXTURE,
    atlas_packets,
    encode_packet,
    RENDER_WIDTH,
)

ROOT = Path(__file__).resolve().parents[1]


def render_frames(
    tunnel, directory, seconds=0, fps=60, duration=0, phase=7, capture="video"
):
    # Keep imports local: normal previews do not need a simulator or Pillow's
    # PPM decoder until a frame is actually captured.
    from PIL import Image
    from tunnel_demo import prepare_frame

    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    first = directory / "frame_000000.png"
    if first.exists():
        raise FileExistsError(
            f"refusing to overwrite {first}; choose an empty directory"
        )
    harness = (
        "build/serial_obj/Vserial_harness"
        if tunnel.config.capacity == 80
        else f"build/gpu-106/width-{RENDER_WIDTH}/serial_obj/Vserial_harness"
    )
    target = (
        ["make", "build/serial_obj/Vserial_harness"]
        if tunnel.config.capacity == 80
        else ["make", "gpu-harness", "GPU_CONFIG=106"]
    )
    try:
        subprocess.run(target, cwd=ROOT, check=True)
    except FileNotFoundError as error:
        raise RuntimeError(
            "make is required to build the Verilator harness"
        ) from error
    except subprocess.CalledProcessError as error:
        raise RuntimeError(
            "failed to build the Verilator harness; see build/serial_compile.log"
        ) from error
    index = 0
    scene_index = 0
    generation = 0
    base = None
    sequence = 0
    interrupted = False
    with tempfile.TemporaryDirectory(prefix="vibe3d-scanout-") as temp:
        dump = Path(temp) / "scanout.ppm"
        command = [
            str(ROOT / harness),
            str(phase),
            "-",
            "--capture-mode",
            f"--dump-path={dump}",
        ]
        if capture == "video":
            command.append("--all-scanouts")
        with subprocess.Popen(
            command,
            cwd=ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            bufsize=1,
        ) as proc:

            def send(op, payload=b"", capture="-", expected=-1):
                nonlocal sequence
                packet = encode_packet(op, sequence, payload)
                sequence = (sequence + 1) & 65535
                proc.stdin.write(f"0 {packet.hex()} {capture} -1 {expected}\n")
                proc.stdin.flush()

            def receive(marker, expected):
                nonlocal index
                while True:
                    line = proc.stdout.readline()
                    if not line:
                        raise RuntimeError(
                            "Verilator exited before producing the expected response"
                        )
                    fields = line.split()
                    if fields and fields[0] == marker:
                        if len(fields) < 2 or int(fields[1]) != expected:
                            raise RuntimeError(
                                f"unexpected Verilator status: {line.strip()}"
                            )
                        return fields
                    if fields and fields[0] == "VIDEO":
                        if len(fields) != 6:
                            raise RuntimeError(
                                f"unexpected Verilator video status: {line.strip()}"
                            )
                        path = directory / f"frame_{index:06d}.png"
                        if path.exists():
                            raise FileExistsError(
                                f"refusing to overwrite {path}; choose an empty directory"
                            )
                        source = Path(f"{dump}.{int(fields[1])}.ppm")
                        with (
                            Image.open(source) as image,
                            path.open("xb") as output,
                        ):
                            try:
                                image.save(output, format="PNG")
                            except BaseException:
                                output.close()
                                path.unlink(missing_ok=True)
                                raise
                        source.unlink()
                        print(
                            f"Wrote {path} (generation={fields[2]}, deadline_error={fields[3]}, "
                            f"scanline_clipped={fields[4]}, peak={fields[5]}/2000 clocks since reset)",
                            flush=True,
                        )
                        index += 1
                        continue
                    print(line, end="", flush=True)

            try:
                send(GET_FEATURES)
                if not tunnel.solid:
                    print(
                        "Uploading atlas to the simulated FPGA...", flush=True
                    )
                    for packet in atlas_packets(
                        *tunnel.atlas(tunnel.config.atlas_height),
                        config=tunnel.config,
                    ):
                        send(WRITE_TEXTURE, packet)
                while not duration or scene_index / fps < duration:
                    path = directory / f"frame_{index:06d}.png"
                    if path.exists():
                        raise FileExistsError(
                            f"refusing to overwrite {path}; choose an empty directory"
                        )
                    frame = prepare_frame(
                        tunnel, seconds + scene_index / fps, base, generation
                    )
                    next_generation = (generation + 1) & 65535
                    send(
                        FRAME_STREAM,
                        transfer_payload(frame.transfer),
                        "ack" if capture == "video" else "dump",
                        next_generation,
                    )
                    fields = receive(
                        "ACK" if capture == "video" else "CAPTURE",
                        next_generation,
                    )
                    if capture == "scene":
                        if len(fields) != 5:
                            raise RuntimeError(
                                "invalid Verilator capture status"
                            )
                        with (
                            Image.open(dump) as image,
                            path.open("xb") as output,
                        ):
                            try:
                                image.save(output, format="PNG")
                            except BaseException:
                                output.close()
                                path.unlink(missing_ok=True)
                                raise
                        print(
                            f"Wrote {path} (generation={fields[1]}, deadline_error={fields[2]}, "
                            f"scanline_clipped={fields[3]}, peak={fields[4]}/2000 clocks since reset)",
                            flush=True,
                        )
                        index += 1
                    scene_index += 1
                    generation = next_generation
                    base = frame.scene
                if capture == "video" and scene_index:
                    # The last commit is at VBlank; advance through a complete
                    # refresh so the final submitted scene is also captured.
                    send(GET_STATUS, capture="dump", expected=generation)
                    receive("CAPTURE", generation)
            except KeyboardInterrupt:
                interrupted = True
                print(f"\nStopped after {index} frames.")
            except BrokenPipeError as error:
                raise RuntimeError(
                    "Verilator exited while receiving commands"
                ) from error
            finally:
                if interrupted:
                    if proc.poll() is None:
                        try:
                            proc.terminate()
                        except ProcessLookupError:
                            pass
                elif proc.stdin and not proc.stdin.closed:
                    try:
                        proc.stdin.close()
                    except BrokenPipeError:
                        pass
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            if not interrupted and proc.returncode:
                raise RuntimeError(
                    f"Verilator exited with status {proc.returncode}"
                )
    return index
