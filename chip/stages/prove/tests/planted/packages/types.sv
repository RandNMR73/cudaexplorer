// Shared by the other files, and brought in by an import in a module's header, which Yosys's own reader refuses.
package types;
  typedef struct packed {
    logic       on;
    logic       last;
    logic [3:0] x;
  } number_t;
  typedef enum logic [1:0] {IDLE, MUL, DRAIN} state_t;
endpackage
