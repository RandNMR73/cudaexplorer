// What the other files share: a number on its way through the grid, and a command.
package types;
  typedef struct packed {
    logic              on;      // there is a number here
    logic              first;   // the first of a tile: the sum starts again
    logic              last;    // the last of a tile: the sum is finished. Only used with OVERLAP, and only on A's numbers
    logic signed [7:0] x;
  } number_t;

  typedef enum logic [2:0] {LOAD, MUL, STORE, WAIT, END} op_t;

  //            x                 y                    count           rows, cols           first, last
  //   LOAD     scratchpad row    main memory byte     rows
  //   MUL      A's first row     B's first row        steps           units with work      start new sums; finish them
  //   STORE                      main memory byte     rows of sums
  //   WAIT     goes on when no load is under way
  //   END      goes on when everything is finished, and stops
  typedef struct packed {
    logic [31:0] x, y;
    logic        last;
    logic [14:0] count;
    op_t         op;
    logic        first;
    logic [5:0]  rows, cols;
  } command_t;                  // 96 bits
endpackage
