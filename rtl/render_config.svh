// A line lasts 2000 render clocks. Stop fragment issue early enough for the
// 12-clock shader drain and the request/completion clock-domain handoff.
`ifndef VIBE3D_LINE_ISSUE_LIMIT
`define VIBE3D_LINE_ISSUE_LIMIT 1960
`endif
`ifndef VIBE3D_LINE_COMPLETE_LIMIT
`define VIBE3D_LINE_COMPLETE_LIMIT 1980
`endif
