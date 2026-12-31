# SizingAgent benchmark

The suite contains 27 fixed-topology circuits under nominal SKY130 TT conditions. Each circuit has a SPICE template and a JSON configuration with parameter bounds, default values and target specifications.

Run from the directory containing `benchmark/` with Python 3.10+ and ngspice on PATH. On Windows use `ngspice_con.exe`. Set `NGSPICE` to override the executable path.

```sh
python -m benchmark --list
python -m benchmark telescopic_ota
python -m benchmark telescopic_ota --params params.json
python -m benchmark --check
```

A parameter file is a JSON object such as `{"W1": 1.8e-5, "L1": 1e-6}`. Widths and lengths are in meters. Omitted parameters use their defaults. Values are clipped to the configured bounds. A design passes when every measured specification meets its target. The check command only checks measurement availability at default values.

## Circuits

| Circuit | Level | Parameters | Specifications |
| --- | --- | ---: | --- |
| `active_load_cs_amp` | easy | 6 | gain_dB, BW_MHz, power_uW |
| `cascode_current_mirror` | easy | 9 | mirror_error_pct, Rout_kOhm, Vout_min |
| `common_gate_amp` | easy | 4 | gain_dB, BW_MHz, power_uW |
| `common_source_amp` | easy | 4 | gain_dB, BW_MHz, power_uW |
| `current_mirror` | easy | 5 | mirror_error_pct, Vout_min, Rout_kOhm |
| `differential_pair` | easy | 4 | gain_dB, BW_MHz, power_uW |
| `diode_load_amp` | easy | 5 | gain_dB, BW_MHz, power_uW |
| `inverter_amp` | easy | 5 | gain_dB, BW_MHz, power_uW |
| `pmos_current_mirror` | easy | 5 | mirror_error_pct, Vout_max, Rout_kOhm |
| `source_degen_cs_amp` | easy | 5 | gain_dB, BW_MHz, power_uW |
| `wilson_current_mirror` | easy | 5 | mirror_error_pct, rout_kohm, vout_min |
| `cascode_cs_amp` | medium | 7 | gain_dB, BW_MHz, power_uW |
| `five_transistor_ota` | medium | 7 | gain_dB, GBW_MHz, phase_margin_deg, power_uW |
| `folded_cascode_pmos_input` | medium | 9 | gain_dB, GBW_MHz, phase_margin_deg, power_uW |
| `pmos_cascode_amp` | medium | 7 | gain_dB, BW_MHz, power_uW |
| `pmos_input_two_stage_ota` | medium | 13 | gain_dB, GBW_MHz, phase_margin_deg, power_uW |
| `pmos_ota` | medium | 7 | gain_dB, GBW_MHz, phase_margin_deg, power_uW |
| `regulated_cascode_cs_amp` | medium | 11 | gain_dB, BW_MHz, power_uW |
| `ring_oscillator_3stage` | medium | 4 | freq_GHz, power_uW |
| `source_follower` | medium | 5 | gain_db, bw_mhz, power_uw |
| `symmetric_ota` | medium | 9 | gain_dB, GBW_MHz, phase_margin_deg, power_uW |
| `telescopic_ota` | medium | 11 | gain_dB, GBW_MHz, phase_margin_deg, power_uW |
| `two_stage_miller_ota` | medium | 13 | gain_dB, GBW_MHz, phase_margin_deg, power_uW |
| `folded_cascode_ota` | hard | 9 | gain_dB, GBW_MHz, phase_margin_deg, power_uW |
| `ldo_regulator` | hard | 11 | accuracy_pct, dropout_mv, psrr_dB, quiescent_power_uW |
| `telescopic_cs_amp` | hard | 12 | gain_dB, BW_MHz, power_uW |
| `three_stage_ota` | hard | 17 | gain_dB, GBW_MHz, phase_margin_deg, power_uW |

## Device models

The bundled 1.8 V NMOS and PMOS TT model files are adapted from the SkyWater SKY130 PDK for ngspice compatibility. The subcircuit parameter declarations and model expressions have been adjusted. The model files retain their copyright notices and [Apache 2.0 license](pdk/sky130_fd_pr/LICENSE).
