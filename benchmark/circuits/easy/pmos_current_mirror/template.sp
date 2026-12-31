* Simple PMOS Current Mirror - SKY130
.lib "{{PDK_LIB}}" tt

.param vdd_val = 1.8
.param iref_val = {{Iref}}

Vdd vdd 0 {vdd_val}

Iref nref 0 {iref_val}

X1 nref nref vdd vdd sky130_fd_pr__pfet_01v8 W={{W1}} L={{L1}}

X2 nout nref vdd vdd sky130_fd_pr__pfet_01v8 W={{W2}} L={{L2}}

Vsweep nout 0 0.9

.control
dc Vsweep 0 1.8 0.01

let iout = abs(i(Vsweep))
let n = length(iout)

let iout_at_0p9 = iout[90]
print iout_at_0p9

let iout_sat = iout[10]
let found = 0
let vout_max = 0
let idx = n - 1
while idx > 0
  if iout[idx] >= 0.95 * iout_sat & found = 0
    let vout_max = idx * 0.01
    let found = 1
  end
  let idx = idx - 1
end
print vout_max

let di = iout[91] - iout[89]
let rout_kohm = 0.02 / abs(di) / 1000
print rout_kohm

.endc

.end
