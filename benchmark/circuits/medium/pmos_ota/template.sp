* PMOS-Input 5-Transistor OTA - SKY130
.lib "{{PDK_LIB}}" tt

.param ibias_val = {{Ibias}}
.param vdd_val = 1.8

Vdd vdd 0 dc {vdd_val}

Vinp vinp 0 dc 0.9 ac 1
Vinm vinm 0 dc 0.9

Itail vdd ptail dc {ibias_val}

X1 vout vinm ptail vdd sky130_fd_pr__pfet_01v8 W={{W1}} L={{L1}}
X2 nmirr vinp ptail vdd sky130_fd_pr__pfet_01v8 W={{W1}} L={{L1}}

X3 nmirr nmirr 0 0 sky130_fd_pr__nfet_01v8 W={{W3}} L={{L3}}
X4 vout nmirr 0 0 sky130_fd_pr__nfet_01v8 W={{W3}} L={{L3}}

CL vout 0 5p

.control
op
let power_uw = abs(v(vdd) * i(Vdd)) * 1e6
print power_uw
ac dec 100 1 10G
let vout_mag = abs(v(vout))
let vout_ph = 180.0 / PI * cph(v(vout))
let gain_db = 20 * log(vout_mag[0]) / log(10)

let gbw_hz = 0
let pm_deg = 0
let found = 0
let idx = 1
while idx < length(frequency) - 1
  if vout_mag[idx-1] >= 1.0 & vout_mag[idx] < 1.0 & found = 0
    let gbw_hz = frequency[idx]
    let pm_deg = 180.0 + vout_ph[idx]
    if pm_deg > 180
      let pm_deg = pm_deg - 360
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
