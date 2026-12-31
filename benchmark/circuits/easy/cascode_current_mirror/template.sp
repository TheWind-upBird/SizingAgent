* Cascode Current Mirror - SKY130

.lib "{{PDK_LIB}}" tt

.param iref_val = {{Iref}}

Vdd vdd 0 dc 1.8

Iref vdd nref dc {iref_val}

X1 n1 n1 0 0 sky130_fd_pr__nfet_01v8 W={{W1}} L={{L1}}

X3 nref nref n1 0 sky130_fd_pr__nfet_01v8 W={{W3}} L={{L3}}

X2 n2 n1 0 0 sky130_fd_pr__nfet_01v8 W={{W2}} L={{L2}}

X4 out nref n2 0 sky130_fd_pr__nfet_01v8 W={{W4}} L={{L4}}

Vout out 0 dc 0.9

.control
op
let iout = abs(i(Vout))
let iref_m = {{Iref}}
let mirror_error = abs(iout - iref_m) / iref_m * 100
print mirror_error

dc Vout 0.3 1.5 0.01
let iout_sweep = -i(Vout)
let di = iout_sweep[61] - iout_sweep[59]
let dv = 0.02
let gout = abs(di / dv)
let rout_kohm = 1.0 / gout / 1000

let target_i = 0.95 * iref_m
let vout_min = 0.4
let k = 0
repeat 121
  if iout_sweep[k] >= target_i
    let vout_min = 0.3 + k * 0.01
    let k = 200
  end
  let k = k + 1
end

print mirror_error
print rout_kohm
print vout_min
.endc

.end
