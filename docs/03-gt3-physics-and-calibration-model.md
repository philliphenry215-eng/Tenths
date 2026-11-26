# 03 — GT3 Physics & Hybrid Calibration Model

## Core Philosophy: Delta-Based Perturbation

Trying to simulate an entire iRacing track and car from zero would mean guessing track bumps, curb shapes, surface grip, wind, and your exact braking habits—which is nearly impossible from the outside.

Instead, Tenths uses **Delta-Based Perturbation Physics**:

1. Your real `.ibt` telemetry lap is the **ground truth baseline**. It already contains every real bump, curb strike, camber change, and driver input at that track.
2. When you click `+2` on a spring, `-1 mm` on front ride height, or `+1` on the rear ARB, Tenths calculates **only the physical change ($\Delta$)** caused by those setup adjustments.
3. Tenths adds those deltas onto your real logged telemetry traces to produce **"Simulated After"** traces.

Think of it like this: *"Given how the car actually behaved on every meter of this lap, how does changing these setup clicks shift the platform and balance?"*

---

## Module A — Aero Platform & Ride Heights

GT3 cars rely heavily on their front splitter and rear diffuser working close to the ground without slamming into the pavement or bottoming onto stiff bump rubbers unpredictably.

### 1. Static Geometry & Baseline Loads

- **Static Ride Heights ($RH_{F0}, RH_{R0}$):** Baseline front and rear static heights extracted from `CarSetup` YAML.
- **Static Rake:** $\text{Rake}_0 = RH_{R0} - RH_{F0}$. Raising the rear or lowering the front increases rake, pulling aero balance forward.
- At every 60Hz sample $t$, the car experiences three dynamic load changes on top of its static corner weights:
  - **Aerodynamic Downforce:** Grows with speed squared ($v(t)^2$), scaled by rear wing angle and dynamic rake:
    $$F_{\text{aero},i}(t) \propto \frac{1}{2}\rho v(t)^2 \cdot C_{L,i}(\text{Wing}, \text{Rake}(t))$$
  - **Longitudinal Pitch Load Transfer (Braking / Acceleration):**
    $$\Delta F_{\text{long}}(t) = \frac{m \cdot a_x(t) \cdot h_{\text{CG}}}{L}$$
    Under braking ($a_x < 0$), load shifts forward onto the front axle (nose dive); under throttle ($a_x > 0$), load shifts rearward (squat).
  - **Lateral Roll Load Transfer (Cornering):**
    $$\Delta F_{\text{lat},i}(t) = \frac{m \cdot a_y(t) \cdot h_{\text{CG}}}{T_i} \cdot \text{LLTD}_i$$
    Outside tires compress while inside tires extend.

### 2. Wheel Rate & Piecewise Bump-Stop Engagement

Garage springs sit inside suspension geometry, so the stiffness felt at the tire patch (**wheel rate**, $K_w$) depends on the car's **motion ratio** ($\text{MR}$):

$$K_w = K_{\text{spring}} \cdot \text{MR}^2$$

When suspension compression $d_c(t)$ exceeds the configured **bump-rubber gap** ($g_{\text{bump}}$), the progressive bump stop engages and adds stiffness $K_{\text{bump}}$:

$$K_{\text{eff},c}(d_c) = \begin{cases} K_{w,c} & \text{if } d_c \le g_{\text{bump},c} \\ K_{w,c} + K_{\text{bump},c} & \text{if } d_c > g_{\text{bump},c} \end{cases}$$

### 3. Simulated Dynamic Ride Height & Bottoming Detection

For each corner $c \in \{\text{LF}, \text{RF}, \text{LR}, \text{RR}\}$, the simulated ride height combines:
1. Your direct static ride height click change ($\Delta RH_{c,\text{static}}$).
2. The dynamic deflection change caused by stiffer/softer springs, updated aero downforce (wing/rake), and bump-rubber gap shifts:

$$RH_{c,\text{sim}}(t) = RH_{c,\text{actual}}(t) + \Delta RH_{c,\text{static}} - \Delta d_{c,\text{elastic}}(t)$$

From `RH_sim(t)`, Tenths computes:
- **Dynamic Rake Trace:** $\text{Rake}_{\text{sim}}(t) = \overline{RH}_{R,\text{sim}}(t) - \overline{RH}_{F,\text{sim}}(t)$
- **Aero Balance Shift ($\Delta \%\text{FrontAero}$):** Driven by rear wing click changes plus dynamic rake change ($\Delta\text{Rake}(t)$).
- **Bottoming-Out / Splitter-Stall Zones:** Samples where $RH_{c,\text{sim}}(t) \le RH_{\text{critical}}$ (default `0–2 mm`, or car-specific floor contact threshold). Tenths reports **% of lap bottoming**, **minimum ride height**, and exact **track corners/sectors** (`LapDistPct`) where contact occurs.

---

## Module B — Mechanical Balance (Understeer / Oversteer)

### 1. Measuring Baseline Understeer From `.ibt`

Tenths measures real-world cornering balance at every sample using the standard **kinematic understeer angle**:

$$\text{US}(t) = \delta_{\text{wheel}}(t) - \frac{L \cdot \dot{\psi}(t)}{v(t)}$$

Where:
- $\delta_{\text{wheel}}(t) = \frac{\text{SteeringWheelAngle}(t)}{\text{SteeringRatio}}$ is the front tire steer angle.
- $L$ is the car's wheelbase.
- $\dot{\psi}(t)$ is `YawRate` and $v(t)$ is `Speed` (evaluated when $v(t) > 12\text{ m/s}$ and $|a_y(t)| > 0.35\text{ g}$).

**How to read the sign:**
- **Positive change ($\Delta\text{US} > 0$):** You have to turn the wheel *more* for the same corner rotation $\rightarrow$ **More Understeer (tighter)**.
- **Negative change ($\Delta\text{US} < 0$):** The car rotates *more* for the same steering input $\rightarrow$ **More Oversteer (looser)**.

### 2. Automatic Corner Phase Segmentation

A setup click rarely affects entry, apex, and exit equally. Tenths automatically tags cornering samples ($|a_y| \ge 0.35\text{ g}$) into three phases:

- **Entry:** `Brake > 0.05` or significant deceleration (`LongAccel < -0.15 g`) while building lateral G.
- **Mid-Corner:** Minimal braking (`Brake <= 0.05`) and low throttle (`Throttle < 0.35`) near peak lateral G.
- **Exit:** Power application (`Throttle >= 0.35`) while still carrying lateral cornering load.

### 3. How Setup Clicks Shift Cornering Balance

Tenths computes balance shifts across four interacting mechanisms:

1. **Lateral Load Transfer Distribution (LLTD):**
   $$\text{LLTD}_F = \frac{K_{\phi,F}}{K_{\phi,F} + K_{\phi,R}}$$
   where $K_{\phi,F}$ and $K_{\phi,R}$ combine each axle's wheel-rate roll stiffness and anti-roll bar (ARB) stiffness. Due to tire load sensitivity, increasing $\text{LLTD}_F$ reduces front axle lateral efficiency relative to the rear $\rightarrow$ **shifts balance toward understeer**.
2. **Speed-Weighted Aero Balance ($\propto v(t)^2$):**
   Aero shifts (rear wing clicks and dynamic rake changes) scale with dynamic pressure $v(t)^2$. A 1-click wing change barely touches a 65 km/h hairpin, while strongly shifting balance in a 220 km/h sweeper.
3. **Entry-Specific Effects (Brake Bias & Pitch Stability):**
   Moving `BrakeBias` forward increases front braking demand (more entry stability / understeer, less rotation on trail-braking). Moving `BrakeBias` rearward frees up entry rotation (oversteer tendency). Stiffening front bump-stop/springs limits sudden nose dive and aero pitch spikes under threshold braking.
4. **Exit-Specific Effects (Differential Preload & Squat):**
   Increasing `DiffPreload` locks the rear wheels together more strongly under initial throttle and coasting transitions—reducing inside wheelspin and adding stability/understeer on turn-in/early throttle (though excessive preload can cause abrupt snap-oversteer if both rears break traction together).

---

## Setup Change Intuition Table (Please Review!)

Before we write code, verify that every sign below matches your real-world GT3 driving experience:

| Setup Change | Aero Platform Effect | Entry Balance | Mid-Corner Balance | Exit Balance |
| :--- | :--- | :--- | :--- | :--- |
| **Lower Front Ride Height** (`-`) | Lower front RH; **higher rake**; higher splitter bottoming risk | Slightly sharper turn-in (aero forward) | **More Oversteer** (higher-speed corners) | Slightly looser in fast exits |
| **Raise Rear Ride Height** (`+`) | Higher rear RH; **higher rake** | Slightly sharper (aero forward) | **More Oversteer** (higher-speed corners) | Slightly looser in fast exits |
| **Add Rear Wing** (`+` clicks) | More rear compression at speed; **aero shifts rearward** | More stable high-speed entry | **More Understeer** at medium/high speed | **More Rear Grip / Stability** |
| **Stiffen Front Springs** (`+`) | Less nose dive under braking; higher min front RH | Less pitch spike; slightly firmer initial response | **More Understeer** (higher front LLTD) | Mild understeer |
| **Stiffen Rear Springs** (`+`) | Less rear squat on throttle; preserves rake under power | Slightly looser under heavy braking (more forward pitch) | **More Oversteer** (lower front LLTD) | Mildly looser on power |
| **Shrink Bump Rubber Gap** (`-` mm) | Earlier bump-stop hit; caps max suspension travel; prevents splitter contact | More stable if front hits early; harsher over big bumps | Shifts toward **Understeer** (if front engages mid-corner) | Depends on front vs. rear axle |
| **Stiffen Front ARB** (`+` clicks) | Almost no effect on straight-line ride height | **More Understeer** on turn-in | **More Understeer** (higher front LLTD) | **More Understeer** (adds power-on push) |
| **Stiffen Rear ARB** (`+` clicks) | Almost no effect on straight-line ride height | **More Oversteer** on turn-in | **More Oversteer** (lower front LLTD) | **More Oversteer** on throttle |
| **Brake Bias Forward** (`+` %) | Slightly more front dive if front locks later | **More Understeer / Stability** on trail-braking | Minimal direct effect | None |
| **Increase Diff Preload** (`+` Nm) | Minimal | **More Understeer / Stability** on off-throttle turn-in | Mild understeer | Locks drive evenly; helps stability until traction limit |

---

## Module C — Two-Tier RSI (Self-Improving Empirical Learning) & Setup Coach

Because **iRacing is a simulation (not textbook real-world physics)**, Tenths is designed to learn *iRacing's actual simulated behavior* over time (**RSI — Recursive Self-Improvement**) while staying helpful and educational for beginner and intermediate drivers:

1. **Mode 1: Single-Lap Physics Estimate (Uncalibrated)**
   - Uses the car profile's physical priors (motion ratios, baseline aero sensitivity, roll stiffness curves).
   - Dashboard badge clearly displays: **`Physics Estimate (Uncalibrated)`**.
2. **Mode 2: Two-Tier Empirical Calibration (2+ `.ibt` Files)**
   - **Car-Global Tier (`car_path`, `track_name = NULL`):** Accumulates every clean A/B setup change pair for a given car (e.g., `fordmustanggt3`) across tracks to learn iRacing's true chassis sensitivities.
   - **Car + Track Tier (`car_path`, `track_name`):** Refines track-specific effects (e.g., Daytona's 31° banking compression or Sebring's bumps) on top of the Car-Global weights.
   - **Step 1 — Distance Alignment:** Resamples clean laps from Session A (old setup) and Session B (new setup) onto an identical 1,000-point `LapDistPct` grid (`0.0%` to `100.0%`).
   - **Step 2 — Input & Condition Filter:** Compares only track points where speed, throttle/brake phase, and fuel load are comparable (accounting for fuel mass differences cleanly).
   - **Step 3 — Residual Fitting:** Measures the *actual* telemetry changes ($\Delta RH_{\text{actual}}$, $\Delta \text{US}_{\text{actual}}$) vs. what Mode 1 predicted.
   - **Step 4 — Bounded Ridge Regression:** Fits calibration multipliers ($\alpha_{\text{aero}}, \alpha_{\text{pitch}}, \alpha_{\text{LLTD}}, \alpha_{\text{bias}}, \alpha_{\text{diff}}$) constrained within safe physical bounds (e.g., `0.4×` to `2.5×`) so noisy data can never flip physical signs or overfit.
   - **Step 5 — Anti-Degradation Audit Log (`prediction_audits`):** Before activating new weights, Tenths scores prediction error before vs. after and records the audit in SQLite—rejecting noisy pairs that worsen fit or carry mismatched track temperatures/inputs.
   - **Step 6 — Stored Per Car & Track:** Saves versioned multipliers in SQLite and displays real accuracy metrics (e.g., **`Calibrated (3 laps) • Ride Height Fit: ±1.3 mm`**).

### Plain-English Setup Coach Layer

To help drivers who know *some* setup theory (or none at all) learn *why* a click works, every Car Profile Adapter pairs each setup parameter with beginner-friendly coaching metadata:
- **Plain-English Meaning:** What the setting controls without engineering jargon.
- **What `+` / `-` Does:** Clear cause-and-effect in iRacing.
- **Beginner Trap / Tip:** Common mistakes (e.g., lowering ride height too far for speed without checking splitter clearance, or forgetting live steering-wheel brake-bias clicks).
