set root [pwd]
file mkdir build/descriptor72/full
foreach directory {rtl constraints assets} {
    set link "build/descriptor72/full/$directory"
    if {![file exists $link]} {file link -symbolic $link "$root/$directory"}
}
cd build/descriptor72/full
source "$root/scripts/build.tcl"
