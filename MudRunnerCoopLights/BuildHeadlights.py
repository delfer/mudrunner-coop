"""Enable the native headlight projector on non-selected physical trucks."""

import argparse
import hashlib
import os
import sys
import tempfile
from pathlib import Path

import pefile


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "MudRunnerGhostMarkers"))
from FullModels import STOCK_HASH, patch_at


PROJECTOR_GATES = (
    (0x8CA5A7, bytes.fromhex("450f44fd")),  # Main chassis.
    (0x89A01D, bytes.fromhex("440f44f6")),  # Attached body with its own projector.
)


def enable_projectors(image):
    pe = pefile.PE(data=image, fast_load=True)
    patched = bytearray(image)
    for rva, original in PROJECTOR_GATES:
        patch_at(patched, pe, rva, original, b"\x90" * len(original))
    return patched


LIGHT_TEST = """
mov r10, qword ptr [r8 + 0x10]
mov r11, qword ptr [r9 + 0x10]
test r10, r10
jz world_changed
test r11, r11
jz world_changed
cmp qword ptr [r10 + 0x380], 0
je attach_failed
cmp qword ptr [r11 + 0x380], 0
je attach_failed

mov byte ptr [r10 + 0x330], 1
mov byte ptr [r11 + 0x330], 0
mov dword ptr [rip + @step], 3
mov rcx, r8
or dword ptr [rcx + 0x5b0], 0xc
lea rdx, [rip + @headlight]
mov r8d, 1
call 0x899f80
mov rcx, qword ptr [rip + @target_truck]
or dword ptr [rcx + 0x5b0], 0xc
lea rdx, [rip + @headlight]
mov r8d, 1
call 0x899f80
mov dword ptr [rip + @state], 3
jmp resume_tick
"""


def build_fixture(stock, control):
    sys.path.insert(0, str(ROOT / "MudRunnerSharedFleet"))
    from BuildWinchFixture import build_pair

    fixture = build_pair(stock, LIGHT_TEST, headlight=True)
    return fixture if control else enable_projectors(bytes(fixture))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", choices=("patched", "control"), help="build an offline two-truck comparison")
    parser.add_argument("--input", type=Path, default=ROOT / "MudRunner.exe")
    parser.add_argument("--expected-input-sha256", default=STOCK_HASH)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not args.output and not args.fixture:
        parser.error("Choose an output file or an offline fixture.")
    default_output = ROOT / ("MudRunner.964086111.exe" if args.fixture == "control" else "MudRunner.964086110.exe")
    destination = (args.output or default_output).resolve()
    if destination in (args.input.resolve(), ROOT / "MudRunner.exe"):
        parser.error("Choose a separate output executable.")

    try:
        source = args.input.read_bytes()
        if hashlib.sha256(source).hexdigest() != args.expected_input_sha256.lower():
            raise ValueError("The source executable does not match the provided SHA-256.")
        image = build_fixture(source, args.fixture == "control") if args.fixture else enable_projectors(source)
        if destination.exists():
            if destination.read_bytes() != image:
                raise ValueError("The destination already contains a different file.")
        else:
            with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=destination.name + ".",
                                             delete=False) as handle:
                staging = Path(handle.name)
            try:
                staging.write_bytes(image)
                os.rename(staging, destination)
            finally:
                staging.unlink(missing_ok=True)
    except (OSError, ValueError, pefile.PEFormatError) as error:
        parser.error(str(error))
    print(f"Built headlight projection patch {destination}")
    print("SHA256:", hashlib.sha256(image).hexdigest().upper())


if __name__ == "__main__":
    main()
