"""What OpenSTA is asked for once it has the design. It writes tables, one line a row, and paths.py reads them."""

# Paths at the ports get groups of their own. Without them, OpenSTA's shortest period leaves out a register altogether when the latest of all paths to it begins at a port.
APART = """group_path -name ports_in -from [all_inputs -no_clocks]
group_path -name ports_out -to [all_outputs]
"""
TCL = APART + r"""
proc full {object} { return [get_full_name $object] }
array set group {}
set f [open groups.tsv]; while {[gets $f line] >= 0} { if {$line ne ""} { lassign [split $line "\t"] name id; set group($name) $id } }; close $f
proc group_of {pin} {
  global group
  set name [string map {"\\" ""} [full $pin]]
  set cell [string range $name 0 [expr {[string last / $name] - 1}]]
  if {[info exists group($cell)]} { return $group($cell) }
  return "port [regsub {\[[0-9]+\]$} $name {}]"
}
foreach way {max min} {
  set f [open ends.$way.tsv w]
  set n 0
  set found {}
  foreach name [concat [lmap c [get_clocks] {get_name $c}] ports_in ports_out] {
    if {[catch {find_timing_paths -path_delay $way -path_group $name -group_path_count 1000000 -endpoint_path_count 1} ends]} { continue }
    array unset seen
    foreach pe $ends {
      set to [get_property $pe endpoint]
      puts $f "[get_property $pe slack]\t[full [get_property $pe startpoint]]\t[full $to]"
      set g [group_of $to]
      if {![info exists seen($g)] && [array size seen] < $most} { set seen($g) 1; lappend found [list $name $to] }
    }
  }
  close $f
  foreach pair $found {
    if {$n >= 2 * $most} { break }
    report_checks -path_delay $way -path_group [lindex $pair 0] -to [lindex $pair 1] -format json -digits 8 > path.$way.$n.json
    incr n
  }
}
set f [open facts.tsv w]
if {$clocked} { puts $f "fastest\t[sta::find_clk_min_period [lindex [get_clocks] 0] 0]" }
close $f
puts "@pulse"
report_check_types -min_pulse_width -digits 5
puts "@slew"
report_check_types -max_slew -violators -digits 5
puts "@capacitance"
report_check_types -max_capacitance -violators -digits 6
puts "@checks"
check_setup -verbose -no_clock -loops
puts "@end"
if {$routed && $clocked} {
  set f [open clock.tsv w]
  foreach pin [all_registers -clock_pins] { puts $f "[full $pin]\t[get_property $pin arrival_max_rise]" }
  close $f
}
"""
