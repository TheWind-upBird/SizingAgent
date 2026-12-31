* Simple LDO Regulator - SKY130
.lib "{{PDK_LIB}}" tt

.param vdd_val = 1.8
.param vref = 1.0
.param ibias_val = {{Ibias}}

Vdd vdd 0 {vdd_val}
Vref ref 0 {vref}

X5 ntail nbias 0 0 sky130_fd_pr__nfet_01v8 W={{W5}} L={{L5}}
Xbias nbias nbias 0 0 sky130_fd_pr__nfet_01v8 W={{W5}} L={{L5}}
Ibias vdd nbias {ibias_val}

X1 net1 fb ntail 0 sky130_fd_pr__nfet_01v8 W={{W1}} L={{L1}}
X2 net2 ref ntail 0 sky130_fd_pr__nfet_01v8 W={{W1}} L={{L1}}

X3 net1 net1 vdd vdd sky130_fd_pr__pfet_01v8 W={{W3}} L={{L3}}
X4 net2 net1 vdd vdd sky130_fd_pr__pfet_01v8 W={{W3}} L={{L3}}

Xpass vout net2 vdd vdd sky130_fd_pr__pfet_01v8 W={{Wpass}} L={{Lpass}}

R1 vout fb {{R1}}
R2 fb 0 {{R2}}

Rload vout 0 10k
CL vout 0 10p

.control
op
let power_uw = abs(v(vdd) * i(Vdd)) * 1e6
print power_uw
let vout_target = 1.5
let accuracy_pct = 100 * abs(v(vout) - vout_target) / vout_target
print accuracy_pct
let vout_dc = v(vout)
let quiescent_power_uw = (abs(i(Vdd)) - v(vout)/10000) * v(vdd) * 1e6
print vout_dc quiescent_power_uw

alter Vdd ac = 1
ac dec 100 1 1G

let psrr_mag = vm(vout)
let psrr_db_abs = 0 - 20 * log(psrr_mag[0]) / log(10)

print psrr_db_abs

dc Vdd 1.8 1.0 -0.001
let found = 0
let idx = 1
if v(vout)[0] >= 1.485 & v(vout)[0] <= 1.515
  while idx < length(v(vout))
    if v(vout)[idx-1] >= 1.485 & v(vout)[idx] < 1.485 & found = 0
      let fraction = (1.485 - v(vout)[idx]) / (v(vout)[idx-1] - v(vout)[idx])
      let crossing_vdd = v(vdd)[idx] + fraction * (v(vdd)[idx-1] - v(vdd)[idx])
      let dropout_mv = 1000 * (crossing_vdd - 1.485)
      print dropout_mv
      let found = 1
    end
    let idx = idx + 1
  end
end
.endc

.end
