* Simple NMOS Current Mirror - SKY130
.lib "{{PDK_LIB}}" tt

.param vdd_val = 1.8
.param iref_val = {{Iref}}

Vdd vdd 0 {vdd_val}

Iref vdd nref {iref_val}

X1 nref nref 0 0 sky130_fd_pr__nfet_01v8 W={{W1}} L={{L1}}

X2 nout nref 0 0 sky130_fd_pr__nfet_01v8 W={{W2}} L={{L2}}

Vsweep nout 0 0.9

.control
op
let power_uw = abs(v(vdd) * i(Vdd)) * 1e6
print power_uw
dc Vsweep 0 1.8 0.01

let iout = abs(i(Vsweep))
let n = length(iout)

let iout_at_0p9 = iout[90]
print iout_at_0p9

let iout_sat = iout[90]
let found = 0
let vout_min = 1.8
let idx = 0
while idx < n
  if iout[idx] >= 0.95 * iout_sat & found = 0
    let vout_min = idx * 0.01
    let found = 1
  end
  let idx = idx + 1
end
print vout_min

let di = iout[91] - iout[89]
let rout_kohm = 0.02 / abs(di) / 1000
print rout_kohm

.endc

.end
