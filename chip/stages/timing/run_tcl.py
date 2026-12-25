"""What OpenSTA is asked for once it has the design. It writes tables, one line a row, and paths.py reads them."""

# Paths at the ports get groups of their own. Without them, OpenSTA's shortest period leaves out a register altogether when the latest of all paths to it begins at a port.
APART = """group_path -name ports_in -from [all_inputs -no_clocks]
group_path -name ports_out -to [all_outputs]
"""
# The shortest period, in ns: where the worst slack is nothing. A path's slack grows by the period, or by half of it when it runs between the clock's two edges. So the period less the worst slack is
# never too short, and is the answer at once when that path has a whole cycle. With half a cycle it is twice the slack; if that goes too far, small steps go on from above. (OpenSTA's own command,
# find_clk_min_period, leaves out the paths with half a cycle, and took minutes for 15,000 cells.)
FASTEST = APART + r"""
set name [get_name [lindex [get_clocks] 0]]
set source [get_property [lindex [get_clocks] 0] sources]
proc worst {period} {
  global name source routed
  create_clock -name $name -period $period $source
  if {$routed} { set_propagated_clock [all_clocks] }
  set ends [find_timing_paths -path_delay max -path_group $name -group_path_count 1 -endpoint_path_count 1]
  return [expr {[llength $ends] ? [get_property [lindex $ends 0] slack] : "none"}]
}
set period 100.0
set slack [worst $period]
set leap 1
for {set i 0} {$slack ne "none" && abs($slack) > 0.00001 && $i < 60} {incr i} {
  if {$slack < 0} { set leap [expr {$i == 0}]; set by 2 } else { set by [expr {$leap && $slack <= $period / 2 ? 2 : 1}] }
  set period [expr {$period - $by * $slack}]
  set slack [worst $period]
}
puts "@fastest [expr {$slack eq {none} ? 0 : $period}]"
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
proc steps {ends file} {                                               ;# the paths already found, step by step. report_checks -to would search the whole design again for each
  set options {-format json -digits 8}
  sta::parse_report_path_options steps options full 0
  sta::redirect_file_begin $file
  sta::report_path_ends $ends
  sta::redirect_file_end
}
foreach way {max min} {
  set f [open ends.$way.tsv w]
  set n 0
  foreach name [concat [lmap c [get_clocks] {get_name $c}] ports_in ports_out] {
    if {[catch {find_timing_paths -path_delay $way -path_group $name -group_path_count 1000000 -endpoint_path_count 1} ends]} { continue }
    array unset seen
    set found {}
    foreach pe $ends {
      set to [get_property $pe endpoint]
      puts $f "[get_property $pe slack]\t[full [get_property $pe startpoint]]\t[full $to]"
      set g [group_of $to]
      if {![info exists seen($g)] && [array size seen] < $most && $n < 2 * $most} { set seen($g) 1; incr n; lappend found $pe }
    }
    if {[llength $found]} { steps $found path.$way.$name.json }
  }
  close $f
}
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
