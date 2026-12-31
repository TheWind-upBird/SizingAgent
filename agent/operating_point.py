def operating_point(raw_output: str) -> dict:

    devices = {}
    lines = raw_output.split("\n")
    i = 0
    while i < len(lines):
        line = lines[i].strip()

        if line.startswith("device") and "m." in line:
            parts = line.split()
            dev_names = parts[1:]
            n_devs = len(dev_names)

            dev_infos = []
            for dn in dev_names:
                inst = dn.split(".")[1] if "." in dn else dn
                dev_type = (
                    "nmos"
                    if "nfet" in dn or "__n" in dn
                    else "pmos"
                    if "pfet" in dn or "__p" in dn
                    else "unknown"
                )
                dev_infos.append({"name": dn, "type": dev_type})

            i += 1
            while i < len(lines):
                pline = lines[i].strip()
                if not pline or pline.startswith("device") or pline.startswith("BSIM"):
                    break
                pparts = pline.split()
                if len(pparts) >= 2:
                    param_name = pparts[0].lower()
                    values = pparts[1 : n_devs + 1]
                    for j, val_str in enumerate(values):
                        try:
                            val = float(val_str)
                            dev_infos[j][param_name] = val
                        except ValueError:
                            dev_infos[j][param_name] = val_str
                i += 1

            for info in dev_infos:
                inst = info["name"].split(".")[1] if "." in info["name"] else info["name"]
                device = {
                    k: info[k]
                    for k in ("type", "id", "gm", "gds", "vgs", "vds", "vbs", "vth", "vdsat")
                    if k in info
                }
                current = info.get("id", 0)
                gm = info.get("gm", 0)
                if (
                    isinstance(current, (int, float))
                    and abs(current) > 1e-15
                    and isinstance(gm, (int, float))
                ):
                    device["gm_over_Id"] = abs(gm / current)
                devices[inst] = device
        else:
            i += 1
    return devices
