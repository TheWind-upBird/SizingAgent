* Common-Source Amplifier with Resistive Load - SKY130
.lib "{{PDK_LIB}}" tt

.param vdd_val = 1.8
.param rload_val = {{R_load}}

Vdd vdd 0 {vdd_val}

X1 vout vin 0 0 sky130_fd_pr__nfet_01v8 W={{W1}} L={{L1}}

Rload vdd vout {rload_val}

CL vout 0 1p

Vin vin 0 DC {{Vbias}} AC 1

.control
op
let power_uw = abs(v(vdd) * i(Vdd)) * 1e6
print power_uw
print v(vout)

ac dec 200 1 10G

let vout_mag = vm(vout)

let gain_db = 20 * log(vout_mag[0]) / log(10)

let gain_lin = vout_mag[0]
let bw3db_target = gain_lin / sqrt(2)
let bw_hz = 0
let found = 0
let idx = 1
while idx < length(frequency) - 1
  if vout_mag[idx-1] >= bw3db_target & vout_mag[idx] < bw3db_target & found = 0
    let bw_hz = frequency[idx]
    let found = 1
  end
  let idx = idx + 1
end
let bw_mhz = bw_hz / 1e6

print gain_db
print bw_mhz

.endc

.end
