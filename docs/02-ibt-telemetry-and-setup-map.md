# 02 — .ibt Telemetry & Setup Map

## What Is an `.ibt` File (and Why Doesn't Tenths Need `.sto`)?

Whenever you drive in iRacing with telemetry recording enabled (`Alt+L` or auto-telemetry on), iRacing saves a file ending in **`.ibt`** inside:

`Documents\iRacing\telemetry\`

Even though `.ibt` looks like one binary file, it actually contains **two things** Tenths needs:

1. **Your Complete Garage Setup & Session Info (Plain-Text YAML):** Right inside the header of the `.ibt` file, iRacing embeds a readable text snapshot of the exact setup you were running (`CarSetup`), plus the car name, track name, weather, and lap splits.
2. **60Hz Sensor Telemetry:** Every 1/60th of a second (`60 Hz`), iRacing records steering angle, throttle, brake, ride heights, shock deflections, speed, yaw rate, G-forces, and more.

Because iRacing encrypts `.sto` setup files, reading your baseline directly from the `.ibt` file guarantees your telemetry and your setup match **100%**.

---

## `.ibt` Binary File Layout (Phase 1 Parser Specification)

iRacing `.ibt` files follow a fixed, little-endian binary structure published in the iRacing SDK (`irsdk_defines.h`):

1. **Main Header (`irsdk_header`, 112 bytes at offset `0`)**
   - `ver`: SDK version integer.
   - `tickRate`: Sample rate (`60` Hz for standard `.ibt` telemetry).
   - `sessionInfoLen` and `sessionInfoOffset`: Byte length and starting offset of the plain-text YAML Session Info block.
   - `numVars`: Total number of telemetry channels recorded in this file.
   - `varHeaderOffset`: Starting byte offset of the channel definitions table.
   - `varBuf[0].bufOffset`: Starting byte offset of the 60Hz telemetry sample rows.
   - `bufLen`: Byte width of a single 60Hz sample row.
2. **Disk Sub-Header (`irsdk_diskSubHeader`, 32 bytes at offset `112`)**
   - Recording timestamps (`sessionStartDate`, `sessionStartTime`, `sessionEndTime`), `sessionLapCount`, and `sessionRecordCount` (total number of 60Hz rows).
3. **Variable Header Table (`irsdk_varHeader`, 144 bytes × `numVars`)**
   - Each 144-byte entry describes one telemetry channel: `type` (char, bool, int, bitField, float, double), byte `offset` inside a row, array `count`, `name` (32 bytes), `desc` (64 bytes), and `unit` (32 bytes).
4. **Session Info YAML Block (`sessionInfoLen` bytes at `sessionInfoOffset`)**
   - Encoded as `windows-1252` (with Latin-1 fallback), containing `WeekendInfo`, `SessionInfo`, `DriverInfo`, `SplitTimeInfo`, and `CarSetup`.
5. **60Hz Sample Buffer (`sessionRecordCount` rows × `bufLen` bytes)**
   - Fixed-width rows that Python can map directly into memory using `numpy.memmap` for sub-second loading of entire stints.

---

## V1 Telemetry Channel Map

### Group 1: Aero Platform & Ride Heights

| Channel Name | iRacing Unit | Tenths Display / Conversion | How Tenths Uses It |
| :--- | :--- | :--- | :--- |
| `LFrideHeight`, `RFrideHeight`, `LRrideHeight`, `RRrideHeight` | `m` (meters) | `mm` ($\times 1000$) | Primary corner ride heights for dynamic rake, aero balance shifts, and bottoming-out detection. |
| `CFSRrideHeight` | `m` (meters) | `mm` ($\times 1000$) | **Center Front Splitter Ride Height** (logged directly on cars such as the Ford Mustang GT3) for true splitter-to-track clearance and stall monitoring. |
| `LFshockDefl`, `RFshockDefl`, `LRshockDefl`, `RRshockDefl` | `m` (meters) | `mm` ($\times 1000$) | Suspension travel from static; also serves as a **fallback** to reconstruct ride-height movement if a specific car masks or clamps direct ride-height channels. |

### Group 2: Mechanical Balance & Car Motion

| Channel Name | iRacing Unit | Tenths Display / Conversion | How Tenths Uses It |
| :--- | :--- | :--- | :--- |
| `SteeringWheelAngle` | `rad` | `deg` ($\times 180/\pi$) | Driver steering input; divided by the car's steering ratio to estimate front wheel steer angle for the understeer calculation. |
| `YawRate` | `rad/s` | `deg/s` | Actual rotation speed of the car; compared against speed and steering angle to compute kinematic understeer/oversteer. |
| `LatAccel` | `m/s^2` | `G` ($\div 9.80665$) | Lateral cornering load used for roll load transfer and Entry/Mid/Exit corner phase detection. |
| `LongAccel` | `m/s^2` | `G` ($\div 9.80665$) | Braking dive (`LongAccel < 0`) and throttle squat (`LongAccel > 0`) for pitch load transfer. |
| `Speed` | `m/s` | `km/h` / `mph` | Drives aerodynamic downforce ($\propto \text{Speed}^2$) and kinematic yaw reference ($\frac{L \cdot \dot{\psi}}{v}$). |
| `Gear` | integer | `R / N / 1..6` | Helps distinguish low-speed mechanical corners from high-speed aero corners and verify gear-limited exit traction. |

### Group 3: Driver Inputs & In-Car Electronics

| Channel Name | iRacing Unit | Tenths Display / Conversion | How Tenths Uses It |
| :--- | :--- | :--- | :--- |
| `Throttle` | `0.0 – 1.0` | `0 – 100%` | Detects corner **Exit** phase and throttle application consistency. |
| `Brake` | `0.0 – 1.0` | `0 – 100%` | Detects corner **Entry** and trail-braking phase. |
| `BrakeABSactive` | `bool` | On / Off | Flags ABS intervention on entry so ABS pulsing isn't misread as setup imbalance. |
| `dcBrakeBias` | `%` | `%` | **Important:** Drivers often click brake bias on the steering wheel mid-stint. Tenths reads live `dcBrakeBias` from telemetry first and falls back to the static YAML value only if `dcBrakeBias` isn't logged. |
| `dcTractionControl`, `dcABS` | integer | Map step | Recorded for context so calibration notes whether electronics changed between laps. |

### Group 4: Lap, Track & Environment Context

| Channel Name | iRacing Unit | Tenths Display / Conversion | How Tenths Uses It |
| :--- | :--- | :--- | :--- |
| `Lap` | integer | Lap number | Groups 60Hz samples into individual laps. |
| `LapDistPct` | `0.0 – 1.0` | `0 – 100%` | Aligns different laps onto the exact same track position for Before vs. After comparisons and calibration. |
| `LapDist` | `m` | `m` / `km` | Physical distance around the circuit for corner labeling and braking-zone markers. |
| `SessionTime` | `s` | `s` | Time axis for lap-time totals and derivative checks. |
| `OnPitRoad` | `bool` | On / Off | Automatically filters out pit-lane samples, out-laps, and in-laps. |
| `TrackTempCrew`, `AirTemp` | `C` | `C` / `F` | Environmental context shown on session cards and used to warn if comparing laps run in wildly different track temperatures. |
| `FuelLevel` | `kg` or `L` | `L` | Tracks fuel weight differences between stints when calibrating multiple `.ibt` files. |

---

## Embedded `CarSetup` YAML & Car Profile Adapters

Inside the `.ibt` Session Info YAML block, iRacing stores the garage setup under `CarSetup:`. In GT3 cars, it is organized into sections like:

```yaml
CarSetup:
  UpdateCount: 4
  TiresAero:
    LeftFront: ...
    AeroSettings:
      RearWingAngle: "6 deg"
  Chassis:
    Front:
      ArbSetting: "3"
      BrakePressureBias: "56.4%"
    LeftFront:
      RideHeight: "55.0 mm"
      SpringRate: "180 N/mm"
      SpringPerchOffset: "32.5 mm"
      BumpRubberGap: "10 mm"
    Rear:
      ArbSetting: "2"
      DiffPreload: "85 Nm"
```

### Why Car Profile Adapters Are Necessary

Even within the GT3 class, iRacing cars do not all share identical garage screens or YAML labels:
- One GT3 car may label the wing `RearWingAngle` in degrees while another labels it `WingSetting` or uses numbered detents.
- Some cars expose `FrontArbBlades` and `RearArbBlades` with numbered clicks (`1–6` or `P1–P6`), while others expose `ArbSetting` or `ArbSize` (`Soft / Medium / Stiff`).
- Spring rates, bump-rubber gap increments, wheelbase ($L$), track width ($T$), steering ratio, and suspension **motion ratios** differ per chassis.

To handle this cleanly without hardcoding one car everywhere, Tenths uses **Car Profile Adapters**—a small configuration module per GT3 car that defines:
1. Exact YAML key mapping into Tenths' standard GT3 setup model (including iRacing's own `TiresAero.AeroBalanceCalc` fields such as `FrontDownforce`, `FrontRhAtSpeed`, and `RearRhAtSpeed` when present).
2. Garage click increment sizes and min/max legal iRacing garage limits (so Tenths never suggests an illegal click!).
3. Physical dimensions (mass, weight distribution, wheelbase, track widths, steering ratio, front/rear motion ratios).
4. Plain-English **Setup Coach** guides explaining what each parameter does and how `+` / `-` changes car feel.

- **First Reference Car Profile:** **Ford Mustang GT3** (`CarPath: fordmustanggt3`, `CarID: 185`).

---

## Clean Lap Filtering Rules

When you load a 15-lap `.ibt` stint, you don't want an out-lap, a pit-in lap, or a lap where you spun in Turn 4 distorting your baseline. Tenths automatically tags each lap as **Clean** or **Excluded** using these rules:

- **Pit Road Check:** Exclude any lap where `OnPitRoad` is true at any point (automatically filters out-laps and in-laps).
- **Completeness Check:** Require `LapDistPct` to start near `0.0` (`< 0.03`) and finish near `1.0` (`> 0.97`), with continuous progress around the circuit.
- **Incident / Spin Guard:** Flag laps with extreme yaw-rate spikes or sudden near-zero speeds mid-track (`Speed < 10 m/s` outside pit lane) as an incident/off-track lap.
- **Driver Choice:** Tenths picks the cleanest representative flying lap automatically as the default baseline, while still letting you manually switch to any lap in the stint.
