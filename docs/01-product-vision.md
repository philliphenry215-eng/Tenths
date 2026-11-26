# 01 — Product Vision & Workflow

## The Problem

Tuning an iRacing setup today usually looks like a slow guessing loop:

1. Guess a setup change in the garage (e.g., *"maybe +2 clicks front ARB and -1.0 mm front ride height"*).
2. Drive an out-lap and 3–5 flying laps to warm up the tires and get clean data.
3. Pull back into the pits and open telemetry—only to realize you went **3 clicks too far** into understeer, bottomed out the splitter in Turn 1, or stopped **2 clicks short** of fixing mid-corner push.
4. Repeat for an hour while track conditions and tire wear shift underneath you.

**Tenths** shortens that loop. Before you click anything in the iRacing garage, you test the clicks virtually against your own logged telemetry and see *directionally and quantitatively* how your car's ride height platform and cornering balance are predicted to respond.

---

## Target Discipline (Version 1)

- **Primary Focus:** **GT3 / Sports Cars**
  GT3 cars share a clear, well-understood balance between aerodynamic platform sensitivity (ride heights, rake, rear wing, bump stops) and mechanical grip (springs, ARBs, brake bias, differential preload). Nailing accuracy on one class first prevents spreading the physics too thin.
- **Future Expansion (Version 2+):** Formula / Open-Wheel cars, Prototypes, and Oval / Stock cars.

---

## The Driver Workflow

Tenths is designed around a straightforward 6-step loop on your Windows PC:

1. **Load a Baseline `.ibt` File**
   Point Tenths to a file in `Documents\iRacing\telemetry\` (or drag and drop it). Tenths automatically reads your embedded garage setup, detects the car and track, and identifies your cleanest flying laps.
2. **Inspect Your Baseline Lap**
   View your actual baseline traces—front/rear dynamic ride heights, bottoming-out zones, and understeer/oversteer balance broken down by **Entry**, **Mid-Corner**, and **Exit**.
3. **Adjust Setup Clicks Virtually**
   Use `+` / `-` buttons matching iRacing's real click increments (ride heights, springs, bump rubber gaps, front/rear ARBs, wing angle, brake bias, diff preload).
4. **Compare "Before vs. Simulated After"**
   Instantly see overlaid telemetry traces showing:
   - **Aero Platform:** How dynamic ride heights, rake, aero balance %, and bottoming zones shift around the lap.
   - **Mechanical Balance:** How entry, mid-corner, and exit understeer/oversteer shifts across every corner.
   - **Race Engineer Summary:** A plain-English bulleted readout (e.g., *"Front bottoming in Turn 1 drops from 4.2% to 0.0%; mid-corner balance shifts mildly toward oversteer"*).
5. **Apply the Garage Change Sheet**
   Export or read a clean **Garage Change Sheet** listing *only* what changed—exact click deltas and target numbers to enter in iRacing's garage.
6. **Calibrate Over Time (Hybrid Engine)**
   After testing a setup change on track, load the new `.ibt` file alongside the old one. Tenths compares *what it predicted* against *what actually happened on track* and automatically tunes its internal physics weights for that car and track.

---

## Version 1 vs. Version 2 Scope

| Feature Area | Version 1 (Build Now) | Version 2 (Planned Later) |
| :--- | :--- | :--- |
| **Car Class** | GT3 / Sports Cars | Open-Wheel, Prototypes, Oval |
| **Setup Input** | Auto-extracted from `.ibt` YAML | Optional HTML/text setup sheet import & comparison |
| **Setup Output** | Exact **Garage Change Sheet** (clicks + target values) | Team setup library & shareable presets |
| **Aero Platform** | Ride height traces, dynamic rake, aero balance shift, bottoming-out detection | Track-sector aero map & yaw-sensitive aero |
| **Mechanical Balance** | Understeer/oversteer gradient by corner phase (Entry / Mid / Exit) via springs, ARBs, brake bias, diff preload | Corner-by-corner lap-time sensitivity estimates |
| **Dampers / Shocks** | *Reserved for V2* (bump stops included in V1) | LS/HS bump & rebound click simulation, shock velocity histograms |
| **Tires & Alignment** | *Reserved for V2* | Hot pressures, camber, toe, I/M/O temperature balance |
| **Calibration** | Hybrid physics + multi-lap Ridge calibration saved locally | Cloud/community calibration priors |
| **Deployment** | Local Windows browser app (`localhost`) | Hosted shareable web app |

---

## Honest Expectations & Design Guardrails

- **Why Tenths doesn't edit `.sto` files directly:** iRacing's `.sto` setup files are encrypted binary files that third-party apps cannot reliably decode or generate. Fortunately, every `.ibt` telemetry file already contains a plain-text copy of your exact garage setup. Reading from `.ibt` and outputting a **Garage Change Sheet** keeps the workflow 100% safe, accurate, and compliant with iRacing.
- **Preserving the real track & your driving:** Tenths does *not* try to replace iRacing's physics engine from scratch. It uses **delta-based perturbation physics**: it keeps all the real track bumps, elevation, curbs, and driver inputs from your `.ibt` lap and computes how your clicks change the car's response on top of that baseline.
- **Single-lap vs. Calibrated accuracy:** From a single `.ibt` file, Tenths gives strong **directional** guidance and realistic magnitude estimates based on standard GT3 vehicle dynamics. Once you feed in a second `.ibt` file with real setup changes, the Hybrid calibration engine dials in your car's specific stiffness and aero sensitivities.
- **Driver adaptation:** On track, a driver naturally tweaks steering or braking slightly when a car gets looser or tighter. Tenths isolates how the *car itself* wants to behave under the baseline lap's conditions—making it easier to feel whether you moved 1 click too far or 2 clicks short.
