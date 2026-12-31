* Two-Stage PMOS-Input Miller-Compensated OTA - SKY130
.lib "{{PDK_LIB}}" tt

.param vdd_val = 1.8
.param ibias_val = {{Ibias}}

Vdd vdd 0 {vdd_val}
Ibias pbias 0 {ibias_val}

X5 ptail pbias vdd vdd sky130_fd_pr__pfet_01v8 W={{W5}} L={{L5}}
Xbias pbias pbias vdd vdd sky130_fd_pr__pfet_01v8 W={{W5}} L={{L5}}

X1 net1 vinp ptail vdd sky130_fd_pr__pfet_01v8 W={{W1}} L={{L1}}
X2 net2 vinm ptail vdd sky130_fd_pr__pfet_01v8 W={{W1}} L={{L1}}

X3 net1 net1 0 0 sky130_fd_pr__nfet_01v8 W={{W3}} L={{L3}}
X4 net2 net1 0 0 sky130_fd_pr__nfet_01v8 W={{W3}} L={{L3}}

X6 vout net2 0 0 sky130_fd_pr__nfet_01v8 W={{W6}} L={{L6}}

X7 vout pbias vdd vdd sky130_fd_pr__pfet_01v8 W={{W7}} L={{L7}}

Cc net2 nmiller {{Cc}}
Rz nmiller vout {{Rz}}

CL vout 0 5p

.param vcm = 0.6
Vicm vinp 0 {vcm}
Vinm vinm vinp 0

.control
op
let power_uw = abs(v(vdd) * i(Vdd)) * 1e6
print power_uw

alter Vinm ac = 1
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
