* Diode-Connected Load Amplifier - SKY130
.lib "{{PDK_LIB}}" tt

.param vdd_val = 1.8

Vdd vdd 0 {vdd_val}

X1 out gate 0 0 sky130_fd_pr__nfet_01v8 W={{W1}} L={{L1}}

X2 out out vdd vdd sky130_fd_pr__pfet_01v8 W={{W2}} L={{L2}}

Vin gate 0 dc {{Vbias}} ac 1
CL out 0 1p

.control
op
let power_uw = abs(v(vdd) * i(Vdd)) * 1e6
print power_uw
ac dec 200 1 10G
let vout_mag = vm(out)
let gain_db = 20 * log(vout_mag[0]) / log(10)

let gain_3db = vout_mag[0] / sqrt(2)
let bw_hz = 0
let idx = 1
while idx < length(frequency) - 1
  if vout_mag[idx-1] >= gain_3db & vout_mag[idx] < gain_3db
    let bw_hz = frequency[idx]
  end
  let idx = idx + 1
end
let bw_mhz = bw_hz / 1e6

print gain_db
print bw_mhz
.endc

.end
