#!/usr/bin/env python3
"""Select unchanged simulation modules from the installed Gowin library.

Other primitives use Verilog constructs unsupported by Verilator. The extracted
vendor model stays in build/ and is never part of the synthesized design.
"""

from pathlib import Path
import re
import sys

source = Path(sys.argv[1]).read_text()
for name in sys.argv[2:] or ("GSR", "ALU54D"):
    match = re.search(
        r"^module\s+" + name + r"\b.*?^endmodule\b", source, re.M | re.S
    )
    if match is None:
        raise ValueError(f"missing {name} in Gowin simulation library")
    print(match[0])
