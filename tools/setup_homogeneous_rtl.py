#!/usr/bin/env python3
"""Create an isolated mixed homogeneous/normal renderer experiment under build/."""

import argparse
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]


def replace_once(source, old, new, name):
    if source.count(old) != 1:
        raise ValueError(f"{name}: expected exactly one matching source block")
    return source.replace(old, new, 1)


def patch_renderer(source):
    if "homogeneous_enabled" in source:
        return source
    source = replace_once(
        source,
        """    wire [2:0] crossing_edge={below_vertex[2]^below_vertex[0],
                              below_vertex[1]^below_vertex[2],
                              below_vertex[0]^below_vertex[1]};""",
        """    // Experiment only: 480 is outside the normal first-edge line range.
    reg homogeneous_mode;
    wire [2:0] crossing_edge=homogeneous_mode ? {ax[2]!=0, ax[1]!=0, ax[0]!=0} :
                             {below_vertex[2]^below_vertex[0],
                              below_vertex[1]^below_vertex[2],
                              below_vertex[0]^below_vertex[1]};""",
        "crossing edge",
    )
    return replace_once(
        source,
        """                            ox<={2'd0,prefetched[1][13:0]}; oy<={3'd0,prefetched[1][28:16]};""",
        """                            homogeneous_mode<={prefetched[19][31:28],prefetched[18][31:27]}==9'd480;
                            ox<={2'd0,prefetched[1][13:0]}; oy<={3'd0,prefetched[1][28:16]};""",
        "mode marker",
    )


def patch_fragments(source):
    if "fog_partial" in source:
        return source
    source = replace_once(
        source,
        """    wire [21:0] fog_scaled={sample_q,4'b0} >> fog_shift;
    wire [3:0] fog_rank={x[0]^y_low[0],x[0],x[1]^y_low[1],x[1]};
    wire [4:0] fog_fraction={1'b0,fog_scaled[3:0]}+{1'b0,fog_rank};""",
        """    // Split the variable shift across two cycles and retain one sample/cycle.
    reg [21:0] fog_partial;
    reg [1:0] fog_high_shift;
    reg [3:0] fog_rank_reg;
    wire [21:0] fog_scaled=fog_partial >> {fog_high_shift,2'b00};
    wire [4:0] fog_fraction={1'b0,fog_scaled[3:0]}+{1'b0,fog_rank_reg};""",
        "fog shift",
    )
    source = replace_once(
        source,
        "    reg [7:0] fog_lookup,fog_gain0,fog_gain;",
        "    reg [7:0] fog_lookup,fog_gain_pre,fog_gain0,fog_gain;",
        "fog gain registers",
    )
    source = replace_once(
        source,
        "    reg [23:0] fog_color0,fog_in_color,fog_color;",
        "    reg [23:0] fog_color_pre,fog_color0,fog_in_color,fog_color;",
        "fog colour registers",
    )
    source = replace_once(
        source,
        """        fog_index_reg<=fog_index;
        fog_lookup<=fog_enabled ? fog_lut[{!fog_bank,fog_index_reg}] : 8'd128;
        fog_gain0<=vertex_color ? 8'd128 : (gouraud ? pixel_light : light_gain);
        fog_gain<=fog_gain0;
        fog_color0<={vertex_r,vertex_g,pixel_blue};
        fog_in_color<=fog_color0;""",
        """        fog_partial<={sample_q,4'b0} >> fog_shift[1:0];
        fog_high_shift<=fog_shift[3:2];
        fog_rank_reg<={x[0]^y_low[0],x[0],x[1]^y_low[1],x[1]};
        fog_index_reg<=fog_index;
        fog_lookup<=fog_enabled ? fog_lut[{!fog_bank,fog_index_reg}] : 8'd128;
        fog_gain_pre<=vertex_color ? 8'd128 : (gouraud ? pixel_light : light_gain);
        fog_gain0<=fog_gain_pre;
        fog_gain<=fog_gain0;
        fog_color_pre<={vertex_r,vertex_g,pixel_blue};
        fog_color0<=fog_color_pre;
        fog_in_color<=fog_color0;""",
        "fog pipeline",
    )
    return replace_once(
        source,
        "wire [3:0] light_read=light_pointer-4'd7;",
        "wire [3:0] light_read=light_pointer-4'd6;",
        "lighting delay",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, default=Path("build/homogeneous-rtl/repro")
    )
    args = parser.parse_args()
    dest = (ROOT / args.output).resolve()
    if not dest.is_relative_to((ROOT / "build").resolve()):
        parser.error("output must be inside build/")
    dest.mkdir(parents=True, exist_ok=True)
    for directory in ("rtl", "constraints", "assets"):
        shutil.copytree(ROOT / directory, dest / directory, dirs_exist_ok=True)
    for filename, patch in (
        ("renderer.sv", patch_renderer),
        ("fragments.sv", patch_fragments),
    ):
        path = dest / "rtl" / filename
        path.write_text(patch(path.read_text()))
    (dest / "build.tcl").write_text(
        "set root [pwd]\n"
        + f"cd {{{dest}}}\n"
        + 'source "$root/scripts/build.tcl"\n'
    )
    print(f"Isolated experiment: {dest}")
    print(
        "Existing synthesis outputs, if any, are stale until rebuilt. Production RTL was not modified."
    )


if __name__ == "__main__":
    main()
