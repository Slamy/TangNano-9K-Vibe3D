#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
gowin_root="${GOWIN_HOME:-/opt/GOWIN/IDE}"
# The command-line build needs no display. Override desktop settings such as
# QT_QPA_PLATFORM=xcb inherited from the invoking terminal.
export QT_QPA_PLATFORM=offscreen
# Avoid selecting GLX for the headless build.
export QT_QPA_OFFSCREEN_NO_GLX=1
# Use Gowin's matching Qt plugins rather than another application's plugins.
export QT_PLUGIN_PATH="$gowin_root/plugins/qt"
export QT_QPA_PLATFORM_PLUGIN_PATH="$gowin_root/plugins/qt/platforms"
# Gowin's bundled FreeType predates the system Fontconfig on newer Linux.
if [[ -f /usr/lib/x86_64-linux-gnu/libfreetype.so.6 ]]; then
    export LD_PRELOAD="/usr/lib/x86_64-linux-gnu/libfreetype.so.6${LD_PRELOAD:+:$LD_PRELOAD}"
fi
export LD_LIBRARY_PATH="$gowin_root/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
if [[ $# -eq 0 ]]; then
    set -- scripts/build.tcl
fi
exec "$gowin_root/bin/gw_sh" "$@"
