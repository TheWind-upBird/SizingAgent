* Folded-Cascode OTA (PMOS-input) - SKY130
.lib "{{PDK_LIB}}" tt

.param vdd_val = 1.8
.param ibias_val = {{Ibias}}

Vdd vdd 0 {vdd_val}

Ibref pbias 0 {ibias_val}
Xpb pbias pbias vdd vdd sky130_fd_pr__pfet_01v8 W=5e-6 L=2e-6

X9 ptail pbias vdd vdd sky130_fd_pr__pfet_01v8 W={{W9}} L={{L9}}

X1 nd1 vinm ptail vdd sky130_fd_pr__pfet_01v8 W={{W1}} L={{L1}}
X2 nd2 vinp ptail vdd sky130_fd_pr__pfet_01v8 W={{W1}} L={{L1}}

Ifold1 nd1 0 {ibias_val}
Ifold2 nd2 0 {ibias_val}

X5 nc1 pbias nd1 vdd sky130_fd_pr__pfet_01v8 W={{W5}} L={{L5}}
X6 vout pbias nd2 vdd sky130_fd_pr__pfet_01v8 W={{W5}} L={{L5}}

X7 nc1 nc1 0 0 sky130_fd_pr__nfet_01v8 W={{W7}} L={{L7}}
X8 vout nc1 0 0 sky130_fd_pr__nfet_01v8 W={{W7}} L={{L7}}

CL vout 0 5p

Vicm vinp 0 dc 0.6
Vinm vinm vinp dc 0 ac 1

.control
op
let power_uw = abs(v(vdd) * i(Vdd)) * 1e6
print power_uw

ac dec 200 1 10G

let vout_mag = vm(vout)
let response = v(vout)
if real(response[0]) < 0
  let response = -response
end
let vout_ph = 180.0 / PI * cph(response)
let gain_db = 20 * log(vout_mag[0]) / log(10)

let gbw_hz = 0
let pm_deg = 0
let found = 0
let idx = 1
while idx < length(frequency)
  if vout_mag[idx-1] >= 1.0 & vout_mag[idx] < 1.0 & found = 0
    let gbw_hz = frequency[idx]
    let pm_deg = 180.0 + vout_ph[idx]
    while pm_deg > 180
      let pm_deg = pm_deg - 360
    end
    while pm_deg <= -180
      let pm_deg = pm_deg + 360
    end
    let found = 1
  end
  let idx = idx + 1
end
let gbw_mhz = gbw_hz / 1e6

print gain_db
print gbw_mhz
print pm_deg

.endc

.end
