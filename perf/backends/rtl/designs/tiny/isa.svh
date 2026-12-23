// The tiny accelerator's instruction word: op[31:26] d[25:22] a[21:18] b[17:14] masked[13] imm[12:0].
// assembler.py holds the same numbers; tests/test_rtl.py checks that the two agree.
localparam logic [5:0]
  NOP = 0, LI = 1, ADDI = 2, ADD = 3, BNE = 4, LOOP = 5, HALT = 6, BARRIER = 7, CORE = 8,
  VADD = 9, VSUB = 10, VAND = 11, VXOR = 12, VMAX = 13, VMIN = 14, VSHR = 15, VLT = 16, VSEL = 17, VMOV = 18, VMASK = 19,
  VMUL = 20, VMAC = 21, VRED = 22, VDIV = 23,
  VLD = 24, VLDP = 25, VST = 26, VSTP = 27, VLDM = 28, VLDMP = 29, VSTM = 30, VSTMP = 31,
  DMAIN = 32, DMAOUT = 33, DMAWAIT = 34;
