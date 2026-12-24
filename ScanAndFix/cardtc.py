#!/usr/bin/env python3
"""Plain-English meanings for the generic (SAE, same on every car) OBD-II trouble codes.

Each entry: code -> (what it usually means, what to check first, can I keep driving).
Drive answers: "yes" (fine for now, book it in), "soon" (drive gently, get it seen this week),
"no" (stop or limp to a garage; damage or danger likely). Families (misfire per cylinder, O2 sensor
per bank/sensor, injector and coil per cylinder) are generated so the wording stays consistent.
Manufacturer codes (P1xxx, P3xxx, most B/C/U) differ per brand; we say so instead of guessing.
"""

YES, SOON, NO = "yes", "soon", "no"
DRIVE_TEXT = {YES: "Usually safe to keep driving; get it looked at when convenient.",
              SOON: "Drive gently and get it checked within days; it can get worse or cause damage.",
              NO: "Don't keep driving if you can avoid it: risk of engine/catalyst damage or a safety problem."}
DRIVE_UNKNOWN = "Unbrick can't tell from this code. If a red warning light is on, or the car drives, brakes, sounds or smells wrong, don't drive it."
_OIL = "Don't run the engine until you have checked the oil level. If the level is right, have a garage test the oil pressure."
_TIMING = "Don't run the engine: if the timing belt or chain slips further it can wreck it. Have the car taken to a garage."
STOP = {"P0093": "Don't start the engine: fuel may be leaking. Keep flames and cigarettes away and have the car taken to a garage.",       # sharper than "if you can avoid it"
        "P0217": "Stop the engine and let it cool for an hour. Never open the coolant cap while it's hot.",
        "P2111": "Don't drive it: the engine may race by itself. Have the car taken to a garage.",
        "P0520": _OIL, "P0521": _OIL, "P0522": _OIL, "P0524": _OIL, "P0016": _TIMING, "P0017": _TIMING, "P0018": _TIMING}
DRIVE_BRAKES = " C codes can mean brakes or steering: have it checked before you rely on them."

T = {}
def add(code, mean, check, drive): T[code] = (mean, check, drive)

# --- fuel and air metering ---
add("P0100", "Air flow (MAF) sensor circuit fault", "MAF plug and wiring; air filter box clips", SOON)
add("P0101", "Air flow (MAF) sensor reading doesn't make sense", "Dirty MAF (clean with MAF spray), air leak after the MAF, clogged air filter", YES)
add("P0102", "Air flow (MAF) sensor signal too low", "MAF plug unplugged/corroded, broken wire", SOON)
add("P0103", "Air flow (MAF) sensor signal too high", "Wiring short, faulty MAF", SOON)
add("P0104", "Air flow (MAF) sensor signal comes and goes", "Loose MAF connector", SOON)
add("P0105", "Manifold pressure (MAP) sensor circuit fault", "MAP sensor plug and its vacuum hose", SOON)
add("P0106", "Manifold pressure (MAP) sensor reading doesn't make sense", "Split vacuum hose to the MAP sensor, vacuum leak", YES)
add("P0107", "Manifold pressure (MAP) sensor signal too low", "MAP connector, wiring", SOON)
add("P0108", "Manifold pressure (MAP) sensor signal too high", "MAP hose off or blocked, wiring", SOON)
add("P0110", "Intake air temperature sensor circuit fault", "IAT sensor plug (often built into the MAF)", YES)
add("P0111", "Intake air temperature sensor reading doesn't make sense", "IAT sensor, plug", YES)
add("P0112", "Intake air temperature sensor signal too low", "Shorted wiring, sensor", YES)
add("P0113", "Intake air temperature sensor signal too high", "Sensor unplugged or broken wire", YES)
add("P0115", "Coolant temperature sensor circuit fault", "Coolant temp sensor plug; coolant level", SOON)
add("P0116", "Coolant temperature sensor reading doesn't make sense", "Coolant level, sensor, thermostat", SOON)
add("P0117", "Coolant temperature sensor signal too low (reads very hot)", "Sensor shorted; check the real temperature gauge", SOON)
add("P0118", "Coolant temperature sensor signal too high (reads very cold)", "Sensor unplugged or broken wire", SOON)
add("P0120", "Throttle position sensor circuit fault", "Throttle body plug, wiring", SOON)
add("P0121", "Throttle position sensor reading doesn't make sense", "Dirty or worn throttle body", SOON)
add("P0122", "Throttle position sensor signal too low", "Throttle body connector", SOON)
add("P0123", "Throttle position sensor signal too high", "Wiring short, throttle body", SOON)
add("P0125", "Engine takes too long to warm up for fuel control", "Thermostat stuck open, coolant temp sensor", YES)
add("P0128", "Engine runs too cool: thermostat probably stuck open", "Thermostat (common, cheap); then coolant temp sensor", YES)
add("P0170", "Fuel trim problem (bank 1)", "Vacuum leaks, MAF, fuel pressure", SOON)
add("P0171", "Running lean (too much air / too little fuel), bank 1", "Vacuum/intake leaks (hiss at idle), dirty MAF, weak fuel pump or filter, PCV hose", SOON)
add("P0172", "Running rich (too much fuel), bank 1", "Leaking injector, dirty MAF, high fuel pressure, stuck purge valve", SOON)
add("P0173", "Fuel trim problem (bank 2)", "Vacuum leaks, MAF, fuel pressure", SOON)
add("P0174", "Running lean (too much air / too little fuel), bank 2", "Vacuum/intake leaks, dirty MAF, weak fuel pump; with P0171 it's usually a shared cause", SOON)
add("P0175", "Running rich (too much fuel), bank 2", "Leaking injector, dirty MAF, high fuel pressure", SOON)
add("P0181", "Fuel temperature sensor reading doesn't make sense", "Sensor and wiring", YES)
add("P0190", "Fuel rail pressure sensor circuit fault", "Rail pressure sensor plug (common on diesels)", SOON)
add("P0191", "Fuel rail pressure sensor reading doesn't make sense", "Fuel filter, sensor, low fuel", SOON)
add("P0192", "Fuel rail pressure sensor signal too low", "Wiring, sensor", SOON)
add("P0193", "Fuel rail pressure sensor signal too high", "Wiring, sensor", SOON)
add("P0200", "Injector circuit fault", "Injector wiring loom", SOON)
for n in range(1, 13):
    add(f"P02{n:02d}", f"Injector circuit fault, cylinder {n}", f"Cylinder {n} injector plug and wiring", NO)
add("P0217", "Engine overheating", "Stop and let it cool for an hour; never open the coolant cap while hot, it can scald you. Then coolant level, fan, water pump", NO)
add("P0219", "Engine over-revved", "Was it revved hard? Otherwise crank sensor", YES)
add("P0230", "Fuel pump circuit fault", "Fuel pump relay and fuse", SOON)
add("P0234", "Turbo overboost", "Wastegate/actuator, boost control solenoid and hoses", SOON)
add("P0299", "Turbo underboost (not enough boost)", "Split boost hose or intercooler pipe, wastegate, turbo", SOON)

# --- misfires ---
add("P0300", "Random/multiple cylinder misfire", "Spark plugs, coils, vacuum leaks, low fuel pressure; if the light is FLASHING, stop", NO)
for n in range(1, 13):
    add(f"P03{n:02d}", f"Misfire in cylinder {n}", f"Petrol: with the engine off and cool, swap cylinder {n}'s coil with a neighbour and see if the misfire moves; then spark plug, injector, compression", NO)
add("P0313", "Misfire detected with low fuel", "Fill up the tank", SOON)
add("P0314", "Single cylinder misfire (cylinder not known)", "Plugs and coils", NO)
add("P0315", "Crank position learn not done", "Usually needs a garage relearn after a crank sensor or ECU job", YES)

# --- knock, crank, cam ---
add("P0325", "Knock sensor circuit fault (bank 1)", "Knock sensor plug and wiring under the intake", YES)
add("P0326", "Knock sensor reading doesn't make sense (bank 1)", "Sensor torque, wiring, wrong fuel grade", YES)
add("P0327", "Knock sensor signal too low (bank 1)", "Connector, wiring", YES)
add("P0328", "Knock sensor signal too high (bank 1)", "Wiring, loose heat shields", YES)
add("P0330", "Knock sensor circuit fault (bank 2)", "Knock sensor plug and wiring", YES)
add("P0332", "Knock sensor signal too low (bank 2)", "Connector, wiring", YES)
add("P0335", "Crankshaft position sensor circuit fault", "Crank sensor and plug; this can make the engine cut out or not start", SOON)
add("P0336", "Crankshaft position sensor signal doesn't make sense", "Crank sensor, reluctor ring, wiring", SOON)
add("P0337", "Crankshaft position sensor signal too low", "Wiring, sensor", SOON)
add("P0338", "Crankshaft position sensor signal too high", "Wiring, sensor", SOON)
add("P0339", "Crankshaft position sensor signal comes and goes", "Loose connector, sensor", SOON)
add("P0340", "Camshaft position sensor circuit fault (bank 1)", "Cam sensor plug; can cause long cranking", SOON)
add("P0341", "Camshaft position sensor signal doesn't make sense (bank 1)", "Sensor, timing belt/chain stretch", SOON)
add("P0342", "Camshaft position sensor signal too low (bank 1)", "Wiring, sensor", SOON)
add("P0343", "Camshaft position sensor signal too high (bank 1)", "Wiring, sensor", SOON)
add("P0345", "Camshaft position sensor circuit fault (bank 2)", "Cam sensor plug", SOON)
add("P0010", "Camshaft timing (VVT) actuator circuit, intake bank 1", "VVT solenoid plug; oil level", SOON)
add("P0011", "Camshaft timing too far advanced, intake bank 1", "Engine oil level and age (old oil causes this), VVT solenoid", SOON)
add("P0012", "Camshaft timing too far retarded, intake bank 1", "Oil level/condition, VVT solenoid", SOON)
add("P0013", "Camshaft timing (VVT) actuator circuit, exhaust bank 1", "VVT solenoid plug", SOON)
add("P0014", "Camshaft timing too far advanced, exhaust bank 1", "Oil level/condition, VVT solenoid", SOON)
add("P0016", "Crank and cam positions disagree (bank 1)", "Timing chain/belt stretched or jumped a tooth; oil level. Get this checked", NO)
add("P0017", "Crank and exhaust cam positions disagree (bank 1)", "Timing chain/belt, VVT", NO)
add("P0018", "Crank and cam positions disagree (bank 2)", "Timing chain/belt", NO)
add("P0020", "Camshaft timing (VVT) actuator circuit, intake bank 2", "VVT solenoid plug", SOON)
add("P0021", "Camshaft timing too far advanced, intake bank 2", "Oil level/condition, VVT solenoid", SOON)

# --- ignition coils ---
add("P0350", "Ignition coil circuit fault", "Coil connectors and fuse", NO)
for n in range(1, 13):
    add(f"P03{50 + n}", f"Ignition coil circuit fault, cylinder {n}", f"Cylinder {n} coil plug and the coil itself", NO)

# --- O2 sensors / heaters (bank x sensor y), generated ---
O2_BASE = {(1, 1): 130, (1, 2): 136, (1, 3): 142, (2, 1): 150, (2, 2): 156, (2, 3): 162}
O2_KIND = ["circuit fault", "signal too low (stuck lean)", "signal too high (stuck rich)", "slow to respond",
           "no activity", "heater circuit fault"]
for (b, s), base in O2_BASE.items():
    where = "before the catalyst" if s == 1 else "after the catalyst"
    for i, k in enumerate(O2_KIND):
        code = f"P0{base + i:03d}"
        chk = ("Sensor heater fuse and plug; often the sensor itself" if i == 5 else
               "Exhaust leak before the sensor, wiring, then the sensor" if i in (1, 2) else "Sensor plug and wiring, then the sensor")
        add(code, f"Oxygen sensor bank {b} sensor {s} ({where}): {k}", chk, YES)
for code, b, s in (("P0030", 1, 1), ("P0036", 1, 2), ("P0050", 2, 1), ("P0056", 2, 2)):
    add(code, f"Oxygen sensor heater control circuit, bank {b} sensor {s}", "Heater fuse, plug, sensor", YES)
for code, b, s in (("P0031", 1, 1), ("P0037", 1, 2), ("P0051", 2, 1), ("P0057", 2, 2)):
    add(code, f"Oxygen sensor heater circuit low, bank {b} sensor {s}", "Plug, wiring, sensor", YES)
for code, b, s in (("P0032", 1, 1), ("P0038", 1, 2), ("P0052", 2, 1), ("P0058", 2, 2)):
    add(code, f"Oxygen sensor heater circuit high, bank {b} sensor {s}", "Wiring short, sensor", YES)

# --- catalyst ---
add("P0420", "Catalytic converter not working well enough (bank 1)", "Rule out exhaust leaks and a lazy rear O2 sensor first; then the catalyst. Fix any misfire first, it kills catalysts", YES)
add("P0421", "Catalyst warm-up efficiency low (bank 1)", "Same as P0420", YES)
add("P0430", "Catalytic converter not working well enough (bank 2)", "Exhaust leaks, rear O2 sensor, then the catalyst", YES)
add("P0431", "Catalyst warm-up efficiency low (bank 2)", "Same as P0430", YES)

# --- EGR ---
add("P0400", "EGR (exhaust gas recirculation) flow fault", "EGR valve clogged with soot", YES)
add("P0401", "EGR flow too low", "Clogged EGR valve or passages; vacuum hose to the valve", YES)
add("P0402", "EGR flow too high", "EGR valve stuck open (rough idle, stalling)", SOON)
add("P0403", "EGR circuit fault", "EGR valve plug and wiring", YES)
add("P0404", "EGR valve position doesn't make sense", "Sticky EGR valve", YES)
add("P0405", "EGR position sensor signal too low", "Wiring, valve", YES)
add("P0406", "EGR position sensor signal too high", "Wiring, valve", YES)

# --- secondary air ---
add("P0410", "Secondary air injection system fault", "Air pump, its fuse and relay, check valve", YES)
add("P0411", "Secondary air injection flow wrong", "Check valve stuck, hoses", YES)
add("P0412", "Secondary air injection valve circuit fault", "Valve plug, wiring", YES)

# --- EVAP (fuel vapour) ---
add("P0440", "Fuel vapour (EVAP) system fault", "Fuel cap first, then EVAP hoses and purge valve", YES)
add("P0441", "EVAP purge flow wrong", "Purge valve stuck, cracked hoses", YES)
add("P0442", "Small EVAP leak", "Fuel cap seal (click it 3 times), then small cracked hoses; a smoke test finds it", YES)
add("P0443", "EVAP purge valve circuit fault", "Purge valve plug and wiring", YES)
add("P0444", "EVAP purge valve circuit open", "Purge valve unplugged, broken wire", YES)
add("P0445", "EVAP purge valve circuit shorted", "Purge valve", YES)
add("P0446", "EVAP vent control fault", "Vent valve (near the charcoal canister) blocked by dirt or spiders", YES)
add("P0447", "EVAP vent valve circuit open", "Vent valve plug", YES)
add("P0448", "EVAP vent valve circuit shorted", "Vent valve", YES)
add("P0449", "EVAP vent valve circuit fault", "Vent valve plug and wiring", YES)
add("P0450", "EVAP pressure sensor fault", "Tank pressure sensor plug", YES)
add("P0451", "EVAP pressure sensor reading doesn't make sense", "Sensor, fuel cap", YES)
add("P0452", "EVAP pressure sensor signal too low", "Sensor, wiring", YES)
add("P0453", "EVAP pressure sensor signal too high", "Sensor, wiring", YES)
add("P0455", "Large EVAP leak", "Fuel cap missing or loose, disconnected EVAP hose", YES)
add("P0456", "Very small EVAP leak", "Fuel cap seal, hoses; often hard to find", YES)
add("P0457", "EVAP leak: fuel cap loose or off", "Tighten the fuel cap until it clicks; the light goes out after a few drives", YES)
add("P0460", "Fuel level sensor circuit fault", "Fuel gauge sender; keep an eye on mileage instead", YES)
add("P0461", "Fuel level sensor reading doesn't make sense", "Fuel level sender", YES)
add("P0462", "Fuel level sensor signal too low", "Sender, wiring", YES)
add("P0463", "Fuel level sensor signal too high", "Sender, wiring", YES)

# --- cooling fans, exhaust pressure, DPF ---
add("P0480", "Cooling fan 1 control circuit fault", "Fan fuse, relay, fan motor. Watch the temperature gauge", SOON)
add("P0481", "Cooling fan 2 control circuit fault", "Fan fuse, relay", SOON)
add("P0471", "Exhaust pressure sensor reading doesn't make sense", "Sensor pipe blocked (diesel)", SOON)
add("P2002", "Diesel particulate filter (DPF) efficiency low", "DPF cracked or sensor hose off", SOON)
add("P2463", "Diesel particulate filter (DPF) too much soot", "Often clears with a steady 20-minute main-road drive (see your handbook); if the light flashes or stays on, a garage. The exhaust gets very hot: don't park on dry grass", SOON)
add("P2452", "DPF pressure sensor circuit fault", "Sensor and its rubber pipes", SOON)
add("P242F", "DPF ash restriction", "DPF full of ash; clean or replace", SOON)

# --- speed sensor, idle ---
add("P0500", "Vehicle speed sensor fault", "Speed sensor/ABS wheel sensor; the speedometer may also be wrong", SOON)
add("P0501", "Vehicle speed sensor reading doesn't make sense", "Sensor, wheel/tyre size", SOON)
add("P0502", "Vehicle speed sensor signal too low", "Wiring, sensor", SOON)
add("P0503", "Vehicle speed sensor signal comes and goes", "Connector, sensor", SOON)
add("P0505", "Idle control system fault", "Clean the throttle body/idle valve; vacuum leaks", YES)
add("P0506", "Idle speed lower than expected", "Dirty throttle body, idle valve", YES)
add("P0507", "Idle speed higher than expected", "Vacuum leak, dirty throttle body", YES)
add("P0508", "Idle control valve circuit low", "Idle valve plug", YES)
add("P0509", "Idle control valve circuit high", "Idle valve", YES)
add("P0520", "Oil pressure sensor circuit fault", "CHECK THE OIL LEVEL NOW, then the oil pressure switch", NO)
add("P0521", "Oil pressure reading doesn't make sense", "Oil level and grade, sensor", NO)
add("P0522", "Oil pressure sensor signal too low", "Oil level; if the oil light is on, stop the engine", NO)
add("P0523", "Oil pressure sensor signal too high", "Sensor, wiring", SOON)
add("P0524", "Engine oil pressure too low", "Stop the engine and check the oil level", NO)
add("P0530", "A/C refrigerant pressure sensor fault", "A/C pressure sensor; low gas", YES)
add("P0562", "System voltage low", "Battery, alternator, belt (see the battery step)", SOON)
add("P0563", "System voltage high", "Possible alternator overcharging; have it tested soon", SOON)
add("P0571", "Brake switch circuit fault", "Brake light switch at the pedal; check your brake lights work", SOON)
add("P0560", "System voltage fault", "Battery and charging", SOON)
add("P0600", "Engine computer (ECU) communication fault", "Battery voltage and earth straps first; then a garage", SOON)
add("P0601", "Engine computer (ECU) memory checksum error", "Garage job (ECU)", SOON)
add("P0602", "Engine computer (ECU) not programmed", "Garage job", SOON)
add("P0603", "Engine computer (ECU) lost its memory", "Often a weak battery or a recent battery disconnect; clears itself", YES)
add("P0604", "Engine computer (ECU) memory error", "Garage job", SOON)
add("P0605", "Engine computer (ECU) memory error", "Garage job", SOON)
add("P0606", "Engine computer (ECU) processor fault", "Check battery and earths first; then a garage", SOON)
add("P0607", "Engine computer (ECU) performance", "Battery, earths, garage", SOON)
add("P0615", "Starter relay circuit fault", "Starter relay and fuse", YES)
add("P0620", "Alternator control circuit fault", "Alternator plug", SOON)
add("P0627", "Fuel pump control circuit open", "Fuel pump relay, fuse, wiring", SOON)
add("P0638", "Throttle actuator control range (bank 1)", "Dirty throttle body; relearn after cleaning", SOON)
add("P0641", "Sensor reference voltage A fault", "A shorted sensor is pulling the 5V supply down; unplug sensors one by one", SOON)
add("P0651", "Sensor reference voltage B fault", "As P0641", SOON)
add("P0670", "Glow plug control module fault (diesel)", "Glow plug relay/module; hard cold starts", YES)
add("P0671", "Glow plug cylinder 1 fault", "Glow plug 1", YES)
add("P0672", "Glow plug cylinder 2 fault", "Glow plug 2", YES)
add("P0673", "Glow plug cylinder 3 fault", "Glow plug 3", YES)
add("P0674", "Glow plug cylinder 4 fault", "Glow plug 4", YES)
add("P0685", "ECU power relay circuit open", "Main relay and fuse", SOON)
add("P0691", "Cooling fan 1 circuit low", "Fan relay, fan", SOON)
add("P0692", "Cooling fan 1 circuit high", "Fan relay", SOON)

# --- transmission basics ---
add("P0700", "Gearbox computer has its own fault stored", "Read the gearbox codes (needs a brand-specific scanner); check gearbox fluid", SOON)
add("P0705", "Gear selector (range) sensor fault", "Selector switch on the gearbox; car may not start in P/N", SOON)
add("P0706", "Gear selector sensor reading doesn't make sense", "Selector switch adjustment", SOON)
add("P0710", "Gearbox fluid temperature sensor fault", "Sensor, wiring", SOON)
add("P0711", "Gearbox fluid temperature reading doesn't make sense", "Fluid level, sensor", SOON)
add("P0715", "Gearbox input speed sensor fault", "Input speed sensor, wiring", SOON)
add("P0720", "Gearbox output speed sensor fault", "Output speed sensor", SOON)
add("P0725", "Engine speed input to gearbox fault", "Crank sensor wiring", SOON)
add("P0730", "Wrong gear ratio", "Gearbox fluid level and condition; slipping clutch packs", SOON)
for g in range(1, 7):
    add(f"P073{g}", f"Wrong gear ratio in gear {g} (slipping)", "Gearbox fluid level and condition, then solenoids", SOON)
add("P0740", "Torque converter clutch circuit fault", "TCC solenoid, fluid", SOON)
add("P0741", "Torque converter clutch stuck off", "Fluid, TCC solenoid; fuel economy drops", SOON)
add("P0742", "Torque converter clutch stuck on", "TCC solenoid; can stall when stopping", SOON)
add("P0743", "Torque converter clutch electrical fault", "Solenoid wiring", SOON)
add("P0750", "Shift solenoid A fault", "Solenoid wiring, fluid", SOON)
add("P0755", "Shift solenoid B fault", "Solenoid wiring, fluid", SOON)
add("P0760", "Shift solenoid C fault", "Solenoid wiring, fluid", SOON)
add("P0765", "Shift solenoid D fault", "Solenoid wiring, fluid", SOON)
add("P0770", "Shift solenoid E fault", "Solenoid wiring, fluid", SOON)
add("P0780", "Gear change problem", "Fluid level, solenoids", SOON)
add("P0841", "Gearbox fluid pressure switch reading doesn't make sense", "Fluid level", SOON)
add("P0850", "Park/neutral switch fault", "Switch adjustment", YES)
add("P0868", "Gearbox fluid pressure low", "Fluid level now", NO)

# --- newer common P0/P2 ---
add("P0087", "Fuel rail pressure too low", "Fuel filter, low-pressure pump, fuel level; diesel: filter and air in the lines", SOON)
add("P0088", "Fuel rail pressure too high", "Pressure regulator, sensor", SOON)
add("P0089", "Fuel pressure regulator performance", "Regulator, filter", SOON)
add("P0093", "Large fuel leak detected", "Don't start the engine; look and smell for fuel from a distance, no flames or cigarettes. Never feel for a leak by hand: fuel in the pipes can be at dangerous pressure", NO)
add("P0068", "Air flow and throttle position disagree", "Intake leak after the throttle, MAF", SOON)
add("P0069", "Manifold and barometric pressure disagree", "MAP sensor, boost leaks", YES)
add("P0071", "Outside air temperature sensor reading doesn't make sense", "Sensor behind the front bumper", YES)
add("P0074", "Outside air temperature sensor signal comes and goes", "Sensor plug", YES)
add("P0097", "Intake air temperature sensor 2 signal too low", "Sensor, wiring", YES)
add("P0098", "Intake air temperature sensor 2 signal too high", "Sensor, wiring", YES)
add("P0102", T["P0102"][0], T["P0102"][1], SOON)
add("P2096", "Fuel trim after the catalyst too lean (bank 1)", "Exhaust leak before the rear O2 sensor", YES)
add("P2097", "Fuel trim after the catalyst too rich (bank 1)", "Leaking injector, front O2 sensor", YES)
add("P2098", "Fuel trim after the catalyst too lean (bank 2)", "Exhaust leak", YES)
add("P2099", "Fuel trim after the catalyst too rich (bank 2)", "Injector, O2 sensor", YES)
add("P2101", "Throttle motor circuit range", "Throttle body plug; clean the throttle body", SOON)
add("P2111", "Throttle stuck open", "Throttle body. Car may go into limp mode", NO)
add("P2112", "Throttle stuck closed", "Throttle body. Limp mode", SOON)
add("P2135", "Throttle position sensors 1 and 2 disagree", "Throttle body connector, throttle body", SOON)
add("P2138", "Accelerator pedal sensors 1 and 2 disagree", "Pedal plug, pedal unit", SOON)
add("P2187", "Running lean at idle (bank 1)", "Vacuum leak (PCV valve, intake gasket, brake servo hose)", YES)
add("P2188", "Running rich at idle (bank 1)", "Leaking injector, purge valve stuck open", YES)
add("P2195", "Front O2 sensor says lean (bank 1)", "Air leak, sensor", YES)
add("P2196", "Front O2 sensor says rich (bank 1)", "Sensor, fuel pressure", YES)
add("P2270", "Rear O2 sensor stuck lean (bank 1)", "Exhaust leak near the sensor, sensor", YES)
add("P2271", "Rear O2 sensor stuck rich (bank 1)", "Sensor", YES)
add("P2279", "Intake air leak", "Hoses, intake gasket, PCV", SOON)
add("P2293", "Fuel pressure regulator 2 performance", "Regulator", SOON)
add("P2404", "EVAP leak-check pump sensor range", "Leak-check pump (canister)", YES)
add("P2610", "ECU internal engine-off timer", "Usually a weak battery; garage if it returns", YES)
add("P2A00", "Front O2 sensor range (bank 1)", "Exhaust leak, sensor", YES)
add("P0442", T["P0442"][0], T["P0442"][1], YES)

# --- C / B / U generic ---
add("U0001", "High-speed CAN network fault", "Battery voltage, then a garage (modules can't talk)", SOON)
add("U0073", "Control module network off", "Battery, CAN wiring", SOON)
add("U0100", "Lost communication with the engine computer", "Battery voltage and earth, ECU fuse", SOON)
add("U0101", "Lost communication with the gearbox computer", "Gearbox computer fuse, wiring", SOON)
add("U0121", "Lost communication with the ABS module", "ABS fuse; normal braking usually still works but the wheels can lock up. Test the brakes gently first, and don't drive if the red brake light is on", SOON)
add("U0140", "Lost communication with the body module", "Body module fuse", YES)
add("U0155", "Lost communication with the instrument cluster", "Cluster fuse", YES)
add("C0035", "Left front wheel speed sensor circuit", "ABS sensor and wiring at that wheel", SOON)
add("C0040", "Right front wheel speed sensor circuit", "ABS sensor and wiring at that wheel", SOON)
add("C0045", "Left rear wheel speed sensor circuit", "ABS sensor and wiring at that wheel", SOON)
add("C0050", "Right rear wheel speed sensor circuit", "ABS sensor and wiring at that wheel", SOON)
add("B0001", "Driver front airbag circuit fault", "Garage job: the airbag may not fire in a crash. Don't touch or test airbag wiring yourself, it can set the airbag off", SOON)
add("B0100", "Airbag / restraint system fault", "Garage job: the airbag may not fire in a crash. Don't touch or test airbag wiring yourself, it can set the airbag off", SOON)

FAMILY = {"P": "Powertrain (engine and gearbox)", "C": "Chassis (brakes, ABS, steering, suspension)",
          "B": "Body (airbags, locks, lights, seats)", "U": "Network (computers not talking to each other)"}


def decode_bytes(b1, b2):
    """Two raw OBD bytes -> 'P0420' style code (None for the 0000 padding)."""
    if b1 == 0 and b2 == 0: return None
    return "PCBU"[b1 >> 6] + str((b1 >> 4) & 3) + f"{b1 & 0xF:X}{b2:02X}"


def explain(code):
    """-> dict(code, family, meaning, check, drive, drive_text, generic)."""
    code = code.upper()
    fam = FAMILY.get(code[:1], "Unknown")
    generic = len(code) == 5 and code[1] in "02" or code[:2] == "P3" and code[2] in "4-9ABCDEF"
    if code in T:
        m, c, d = T[code]
        return dict(code=code, family=fam, meaning=m, check=c, drive=d, drive_text=STOP.get(code) or DRIVE_TEXT[d], generic=True)
    if code[1:2] in ("1", "3") and code[:1] == "P" or code[:1] in "BCU" and code[1:2] in ("1", "2"):
        m = "Manufacturer-specific code: its meaning depends on the make. Search the code together with your car's make and model"
    elif fam == "Unknown": m = "Not a code Unbrick knows"
    else:
        m = "Generic code not in Unbrick's table. Search the code with your make and model"
    return dict(code=code, family=fam, meaning=m, check="Look the code up before driving far", drive=SOON, drive_text=DRIVE_UNKNOWN + (DRIVE_BRAKES if code[:1] == "C" else ""), generic=generic)
