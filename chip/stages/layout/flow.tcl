# From a netlist to routed wires, in OpenROAD. run.py writes settings.tcl, which sets the array S, and reads what this leaves. After each step: a line in steps.txt, and what is there as a DEF file.
source settings.tcl
foreach {k v} $S(env) { set ::env($k) $v }
set_thread_count $S(threads)
set began [clock milliseconds]

proc note {kind args} { set f [open steps.txt a]; puts $f [join [concat $kind $args] "\t"]; close $f }
proc step {name body} {
  note begin $name
  puts "@step $name"
  set t [clock milliseconds]
  if {[catch {uplevel #0 $body} said]} { note failed $name [expr {[clock milliseconds] - $t}] [string map {"\n" " " "\t" " "} $said]; puts "@failed $name: $said"; exit 3 }
  note end $name [expr {[clock milliseconds] - $t}]
  if {$name in {read place clock global_route route}} { census $name }
}
proc fact {name value} { note fact $name $value }
proc slack {when} {
  if {$::S(clock) eq ""} { return }
  fact "setup_slack_ns.$when" [format %.6g [sta::worst_slack -max]]
  fact "hold_slack_ns.$when" [format %.6g [sta::worst_slack -min]]
}
# Which cells there are after a step, for the list of what the layout added and changed
proc census {name} {
  set f [open cells.$name.txt w]
  foreach i [[ord::get_db_block] getInsts] { puts $f "[string map {"\\" ""} [$i getName]]\t[[$i getMaster] getName]" }
  close $f
}
# Repairing the timing can leave a net for a constant 0 or 1 behind (zero_, one_) that nothing is joined to. The router stops at such a net. One with a pin on it stays, and stops the run
proc drop_empty_supplies {} {
  foreach n [[ord::get_db_block] getNets] {
    if {[$n getSigType] in {GROUND POWER} && ![$n isSpecial] && [llength [$n getITerms]] == 0 && [llength [$n getBTerms]] == 0} {
      puts "@dropped the net [$n getName], which nothing is joined to"
      odb::dbNet_destroy $n
    }
  }
}
proc room {} { return [expr {[[ord::get_db_block] getDbUnitsPerMicron] * 1.0}] }

step read {
  if {$S(before) ne ""} { source $S(before) }
  read_lef $S(tech)
  read_lef $S(cells)
  foreach f $S(libs) { read_liberty $f }
  read_verilog $S(netlist)
  link_design $S(top)
  foreach c $S(dont) { catch {set_dont_use $c} }
  source $S(rc)                                    ;# in the library's own units, so before the next line
  set_cmd_units -time ns -capacitance pF -resistance kOhm -voltage V -current mA -power mW -distance um
  source constraints.sdc
}

step floorplan {
  set area 0.0
  foreach i [[ord::get_db_block] getInsts] { set m [$i getMaster]; set area [expr {$area + [$m getWidth] * [$m getHeight] / [room] / [room]}] }
  set side [expr {sqrt($area * 100.0 / $S(utilisation))}]
  fact asked_side_um [format %.3f $side]
  if {$side < $S(least)} { set side $S(least) }
  fact cells_um2_in [format %.3f $area]
  set m $S(margin)
  set far [expr {$side + 2 * $m}]
  initialize_floorplan -die_area "0 0 $far $far" -core_area "$m $m [expr {$side + $m}] [expr {$side + $m}]" -site $S(site)
  set rows 0.0
  foreach r [[ord::get_db_block] getRows] { set b [$r getBBox]; set rows [expr {$rows + ([$b xMax] - [$b xMin]) * 1.0 * ([$b yMax] - [$b yMin]) / [room] / [room]}] }
  fact core_um2 [format %.3f $rows]
  source $S(tracks)
  source $S(tap)
  source $S(connect)
  global_connect
  source $S(power)
  pdngen
  write_def floorplan.def
}

step place {
  set_routing_layers -signal $S(signal) -clock $S(clocks)
  set_global_routing_layer_adjustment $S(signal) $S(adjust)
  place_pins -hor_layers $S(hor) -ver_layers $S(ver)
  set even [gpl::get_global_placement_uniform_density]
  set density [expr {min(1.0, max(0.6, $even + 0.05))}]
  fact density [format %.3f $density]
  global_placement -density $density {*}[expr {$S(clock) eq "" ? {} : {-timing_driven}}] -routability_driven
  estimate_parasitics -placement
  buffer_ports
  repair_design
  detailed_placement
  check_placement -verbose
  estimate_parasitics -placement
  slack place
  write_def place.def
}

if {$S(clock) ne ""} {
  step clock {
    repair_clock_inverters
    clock_tree_synthesis -buf_list $S(clock_buffers) -root_buf [lindex $S(clock_buffers) 0] -sink_clustering_enable
    set_propagated_clock [all_clocks]
    estimate_parasitics -placement
    repair_clock_nets
    detailed_placement
    estimate_parasitics -placement
    repair_timing -setup
    repair_timing -hold
    detailed_placement
    check_placement -verbose
    estimate_parasitics -placement
    slack clock
    write_def clock.def
  }
}

step global_route {
  drop_empty_supplies
  pin_access
  global_route -allow_congestion -congestion_report_file congestion.rpt -verbose
  repair_antennas
  check_placement -verbose
  estimate_parasitics -global_routing
  slack global_route
}

step route {
  detailed_route -output_drc router.rpt -output_maze maze.log -verbose 1 -droute_end_iter 64
  # The repair above went by the planned wires. The real ones can still collect too much charge: this adds diodes and routes again with the options above, until there is nothing left to add
  set found [check_antennas]
  fact antennas_first $found
  if {$found > 0} { repair_antennas -iterations 5 }
  check_antennas -report_file antennas.rpt
}

step finish {
  filler_placement $S(fill)
  global_connect
  check_placement -verbose
  write_def route.def
  write_db route.odb
  write_verilog -remove_cells "$S(fill) $S(tapcell)" route.v
  if {$S(cdl) ne ""} { write_cdl -include_fillers -masters $S(cdl) route.cdl }
  write_sdc -no_timestamp route.sdc
}

# The files above are written before this: extracting drops the small patches of metal that the router adds to shapes that would be too small, and a DEF written after it breaks
# the rule for the least area of metal
step extract {
  define_process_corner -ext_model_index 0 X
  extract_parasitics -ext_model_file $S(rcx)
  write_spef route.spef
  read_spef route.spef
  slack route
  report_checks -path_delay max
  report_checks -path_delay min
}
fact seconds [expr {([clock milliseconds] - $began) / 1000.0}]
puts "@done"
