# Canon PRO-300 Smart Ink Swap Advisor — Feature Concept, Research & Design Plan

## 1. Problem Statement & Core Hypothesis

Whenever one or more ink tanks are replaced on the **Canon imagePROGRAF PRO-300**, closing the top cover triggers a heavy automatic priming/cleaning cycle. If other cartridges are already low, two costly failure modes occur:

1. **Cascade ("Domino") Swap:** The flush from replacing Tank A pushes Tank B to 0% (or near empty), forcing a second cover-open swap almost immediately. Every tank in the printer pays for **two** heavy cycles back-to-back (and Tank A's brand-new cartridge is flushed twice).
2. **Stranded Tank / Isolated Future Swap:** Tank B survives the flush at ~8–12% while all other replaced tanks are back at ~80–95%. Tank B is then guaranteed to hit 0% *alone* long before any other tank needs replacing, triggering an entire extra swap flush across 9 healthy cartridges.

**Hypothesis:** By empirically measuring the true ink & absorber cost of a swap-induced cleaning cycle and projecting upcoming tank depletions, `pro300_tracker` can recommend **which cartridges to bundle in the next swap**, quantify **upfront switch cost vs. net ink saved**, and reduce wear on the non-user-replaceable Fixed Ink Absorber.

---

## 2. Literature Summary (What Is Known Online)

- **Cartridge Capacity:** Each genuine PFI-300 tank holds **14.4 ml** of pigment ink across 10 channels (`MBK`, `PBK`, `GY`, `C`, `PC`, `M`, `PM`, `Y`, `R`, `CO`).
- **No Single-Channel Purge:** Canon's capping/suction mechanism cannot purge a single nozzle row in isolation. Manual cleanings operate on **All Colors (10 channels)** or two **5-channel Ink Groups**:
  - **Group 1:** `PBK`, `GY`, `C`, `PC`, `MBK`
  - **Group 2:** `M`, `Y`, `PM`, `R`, `CO`
- **Cover-Open & Replacement Cycles:** Replacing tanks triggers an automatic priming/mixing/cleaning sequence upon closing the cover. Community consensus strongly recommends bundling near-empty tanks in **one cover-open session**.
- **Fixed Ink Absorber (Hidden Hardware Cost):** Unlike the PRO-1000 (user-swappable MC-20 maintenance cartridge), the PRO-300 routes purged ink to internal felt pads. When saturated, the printer locks out with **Error 1700 / Support Code 5B00** (depot service or unofficial teardown/reset). Avoiding redundant swap flushes directly preserves printer lifespan.
- **Unpublished by Canon:** Exact ml/% consumed per automated replacement cycle, and whether a 1-tank swap costs the exact same as a multi-tank swap.

---

## 3. Phase 0 Empirical Measurements (Live PRO-300 Data)

### Measurement #1 — 5-Tank Swap Session (`2026-12-29`, `snap #17` → `snap #18`)
- **Context:** Printer sat idle 10 days; wake-up agitation pushed `Y` to `0%` (`PBK:0%, GY:0%, Y:0%` forced) and `R` to `6%`. User bundled **5 tanks** (`PBK, GY, Y, R, CO`) in one cover-open session. One queued built-in Nozzle Check printed automatically after swap (`pages` remained `88` — nozzle checks do not increment the SNMP page counter and use a negligible fraction of 1%).
- **Unit Price:** €17.50 / cartridge (€0.175 per 1%).

| Group | Channel | Before | After | Drop | Notes |
|---|---|---:|---:|---:|---|
| Unchanged (Grp 1) | `MBK` | 16% | 11% | **-5%** | |
| Unchanged (Grp 1) | `C` | 20% | 15% | **-5%** | |
| Unchanged (Grp 1) | `PC` | 16% | 10% | **-6%** | |
| Unchanged (Grp 2) | `PM` | 22% | 17% | **-5%** | |
| Unchanged (Grp 2) | `M` | 30% | 25% | **-5%** | |
| **Unchanged Subtotal** | **5 ch** | | | **-26% (€4.55)** | **Avg: 5.2% / channel** |
| New Tank (from 100%) | `PBK` | 0% | 95% | **-5%** | Forced empty |
| New Tank (from 100%) | `GY` | 0% | 96% | **-4%** | Forced empty |
| New Tank (from 100%) | `Y` | 0% | 95% | **-5%** | Forced empty |
| New Tank (from 100%) | `R` | 6% | 95% | **-5%** | Bundled (€1.05 forfeited) |
| New Tank (from 100%) | `CO` | 8% | 95% | **-5%** | Bundled (€1.40 forfeited) |
| **New Tank Prime Subtotal** | **5 ch** | | | **-24% (€4.20)** | **Avg: 4.8% / channel** |
| **TOTAL SWAP FLUSH** | **All 10 ch** | | | **-50% (€8.75)** | **~7.2 ml total (~5.0% / channel)** |

- **Absorber Impact:** Remained `70%` (did not cross the next 1% integer boundary on this event; for reference, `2026-12-18` `snap #13` dropped `-38%` across all 10 channels during a heavy pre-print cycle and moved absorber `71% → 70%`).
- **Key Confirmations:**
  1. **All 10 channels are purged equally (~5% each)** — across *both* Ink Groups and across *both* unchanged and newly installed tanks.
  2. **Bundling `R (6%)` and `CO (8%)` immediately paid off:** Forfeited **€2.45** (`14%`) to avoid an **~€8.75** (`50%`) near-immediate cascade/follow-up flush → **~€6.30 net savings** + 1 avoided absorber flush.
  3. **App Accounting Gap Discovered:** Current `record_snapshot()` (`events #91`) logged only `-26% (€4.55)` on unchanged channels and did **not** record the `-24% (€4.20)` priming loss (`100% → 95/96%`) on the newly installed tanks or the `14% (€2.45)` abandoned ink in the discarded tanks.

### Remaining Phase 0 Open Question (To Verify on a Future Swap)
- **Single-tank vs. multi-tank scaling:** Does a **1-tank swap** also consume ~5% across all 10 channels ($F_{\text{base}} \approx 50\%$, $F_{\text{per-tank}} \approx 0\%$), or does the flush scale with the number of replaced tanks ($F(k) = F_{\text{base}} + k \cdot F_{\text{per-tank}}$)?
  - *Crucial implication:* Only the **fixed per-session cost** $F_{\text{base}}$ is saved by bundling. Until a 1-tank or 2-tank swap is logged, the model assumes $F_{\text{base}} \approx 10 \cdot d \cdot C$ (~50% / €8.75) with a clear calibration confidence note, and will automatically fit $F_{\text{base}}$ vs. $F_{\text{per-tank}}$ once swaps of varying sizes $k$ are observed.

---

## 4. Optimization Mechanics (Exact Model)

### Variables
- $d$ = empirical flush drop per channel (~`5.0%` from Measurement #1).
- $F_{\text{base}}$ = fixed cost of one swap session across all 10 channels (~`50%` × avg tank price ≈ **€8.75**), plus optional user-chosen absorber-wear weight $W_{\text{abs}}$.
- $r_i$ = current remaining ink `%` of channel $i$, with unit price $C_i$.
- $b_i$ = estimated drain rate of channel $i$ (rolling `%` per week/print from snapshots, falling back to uniform drain when history is sparse — a reasonable default for low-volume PRO-300 printing where idle/cleaning cycles dominate).

### Why a Naive Single-Tank Threshold Fails (and What Replaces It)
Comparing a single tank's remaining value ($r_B \cdot C_B < F_{\text{base}}$) in isolation has two flaws:
1. **Cluster Blindness:** If Tank B is at `15%` and Tank C is at `17%`, bundling *only* B doesn't avoid a flush (C still triggers one right after). You must evaluate bundling the **cluster `{B, C}` together** against the 1 flush they would jointly trigger.
2. **Wait-for-the-Next-Bus Opportunity Cost:** Even if $r_D \cdot C_D < F_{\text{base}}$ (say `M` at `30%`, €5.25 < €8.75), if other tanks (`PC 10%`, `MBK 11%`) will force a swap much sooner, you shouldn't throw away 30% of `M` today — wait until those other tanks force a swap and evaluate `M` when it's much lower.

### The Breakpoint / Lookahead Bundle Algorithm
Because there are only **10 channels**, evaluating *all* logical bundle breakpoints is exact and instant:

1. **Project to Next Trigger (`t_next`):**
   - If any tank is already at `0%` (or `≤ 2%` critical threshold), `t_next = 0` (**Swap Now** mode).
   - Otherwise (**Planning Ahead** mode), project forward until the soonest tank hits `0%` using drain rates $b_i$, giving projected levels $\hat{r}_i$ at the moment the swap is forced.
2. **Sort channels by projected level / time-to-empty:** $i_1, i_2, \dots, i_{10}$ (where $\hat{r}_{i_1} = 0\%$).
3. **Evaluate candidate nested bundles** $S_k = \{i_1, \dots, i_k\}$ for $k = 1 \dots 10$:
   - **Rule A — Mandatory Cascade Protection:** Any channel with $\hat{r}_i \le d + \text{margin}$ (e.g., `≤ 6%`) will die during or right after this swap flush; it is automatically flagged **Cascade Risk (Bundle)**.
   - **Rule B — Stranded Tank / Cluster Savings:** Compare stopping at bundle $S_k$ vs. expanding to $S_m$ ($m > k$):
     - **Marginal Abandoned Ink Cost:** $\Delta \text{Forfeit} = \sum_{j=k+1}^{m} \hat{r}_{i_j} \cdot C_{i_j}$
     - **Marginal Flush Savings:** Look at the next unbundled tank $i_{m+1}$ after the swap flush (its post-flush level is $\hat{r}_{i_{m+1}} - d$). If skipping $\{i_{k+1} \dots i_m\}$ would force **1 extra swap cycle** before $i_{m+1}$ runs out (e.g., `M` stranded at `10%` while the other 9 tanks are at `80–95%`), expanding from $S_k$ to $S_m$ saves $F_{\text{base}}$ (one full swap flush + absorber wear).
     - **Net Savings of Expanding:** $\text{Net} = F_{\text{base}} - \Delta \text{Forfeit}$ (positive → worth bundling!).
   - Pick the optimal bundle $S^*$ that maximizes total net savings over the upcoming cycle without discarding healthy tanks that will naturally reach a later swap.

#### Concrete Walkthrough Using Current Live Levels (`snap #18`, `2026-12-29`)
Current levels: `PC:10%, MBK:11%, C:15%, PM:17%, M:25%`, and `PBK/GY/Y/R/CO: 95–96%`.
Projecting forward ~10% uniform drain until `PC` hits `0%`:
- Projected levels at trigger: `PC:0%, MBK:1%, C:5%, PM:7%, M:15%`, others `~85%`.
- **Swap only `PC` (1 tank):** `MBK` & `C` hit `0%` *during* the flush, `PM` drops to `2%` → **Immediate cascade**.
- **Swap 4 tanks (`PC + MBK + C + PM`):** Forfeits `13%` (€2.28). After the `-5%` flush, **`M` is stranded at `10%`** while all 9 other tanks are `80–95%` → guaranteed solo flush later (`-50%` / €8.75).
- **Swap all 5 tanks (`PC + MBK + C + PM + M`):** Forfeits `28%` (€4.90) total (`+€2.63` for `M`), avoids `M`'s solo €8.75 flush → **+€6.12 net savings vs. 4-tank swap** (and **+€30.10** vs. 5 separate swaps), resets printer floor to **~80%**, and saves **1 full absorber flush**.

---

## 5. In-App Reporting & UX Design (Ink Tanks Page)

Rename the **"Ink Levels"** tab and card heading to **"Ink Tanks"** (across navigation, card title, and docs). Keep the existing clean, glanceable layout of `#tab-ink` ([index.html](file:///d:/AI_projects/printercosts/pro300_tracker/static/index.html#L140-L173)) and add two tightly integrated pieces:

### A. Subtle Indicators on the Existing 10-Channel Ink Rack (`#ink-rack`)
- **Flush-zone reference line:** A faint horizontal tick at the empirical flush drop `d` (~`5%`) on each vertical tank bar so it's immediately obvious when a tank enters the "1 flush away from empty" zone.
- **Role badge under/above each tank bar** (only shown when relevant):
  - `Empty` / `Next` (red/orange) for the forced or soonest-to-empty tank(s).
  - `Bundle` (amber/accent) for tanks included in the recommended next swap bundle.

### B. New "Next Ink Swap Plan" Card (Below `.ink-card` on the Ink Levels Tab)
Matches the visual style of `.spend-overview-card` (compact metric strip + clean breakdown table), adapting automatically between two states:

1. **Mode 1: Planning Ahead** *(all tanks > 2%, like right now)*
   - **Headline:** *"Next swap likely triggered by **`PC` (10%)** — recommended bundle: **5 tanks (`PC, MBK, C, PM, M`)**"*
   - **4-Tile Summary Strip:**
     - **Recommended Bundle:** `5 cartridges` (`PC, MBK, C, PM, M`)
     - **Cost to Switch (New Tanks):** `€87.50` *(5 × €17.50 upfront purchase cost)*
     - **Est. Forfeited Ink:** `~€4.90` *(~28% remaining across bundled tanks at swap time)*
     - **Est. Net Savings:** **`+€6.12`** *(vs. leaving `M` stranded; avoids 1 flush + absorber wear)*
   - **Interactive What-If Selector (10 channel pills/checkboxes):**
     - Pre-checks the recommended bundle (`PC, MBK, C, PM, M`).
     - User can toggle any tank on/off (e.g., if they don't have a spare `M` cartridge on hand) and immediately see:
       - Updated **Cost to Switch** (cash outlay)
       - Updated **Forfeited Ink**
       - **Post-Flush Preview:** *"After this swap's -5% flush, lowest remaining tank will be `M` at ~10% (stranded — next flush est. ~€8.75)"* vs. *"Lowest remaining tank will be `PBK` at ~80%."*
   - **Spares / Shopping Reminder:** Highlights which tanks are in the next projected bundle so the user knows which spare cartridges to have on hand *before* the printer locks on an empty tank.

2. **Mode 2: Swap Needed Now** *(any tank at `0%` or `≤ 2%`)*
   - Card shifts to an actionable accent border: **Swap Now — Recommended Bundle**.
   - Groups tanks into **Must Swap**, **Recommended to Bundle** (with individual/cluster net savings), and **Wait (Safe After Flush)** showing exact post-flush levels (`level - d`).
   - Shows exact numbers using **live levels** (zero drain projection needed!) plus a 1-line calibration reminder: *"Swap selected tanks in one cover-open session, then click **Poll Printer** before printing to update flush calibration."*

3. **Collapsible "Swap Flush Calibration" Footer**
   - Displays current empirical baseline: e.g., *"Calibrated from 1 measured swap: ~5.0%/channel (~€8.75 per flush)"* (with a subtle badge noting when single-tank swap data is still pending).
   - Expandable table of logged swap sessions showing date, tanks swapped, unchanged drop %, new-tank priming drop %, total flush cost, forfeited ink, and estimated savings.

### C. Complementary Improvement in Activity Log & Accounting (No Double-Counting)
- **Spend tab totals stay untouched** (full cartridge purchase price already accounts for all ink bought).
- **Enriched `maintenance` / `cartridge_change` telemetry in `database.py`:**
  - Tag swap-induced `maintenance` events with `"trigger": "cartridge_swap"` (vs. `"idle_or_manual"`).
  - Record `unchanged_drop_pct`, `new_tank_prime_drop_pct`, `total_flush_pct`, `abandoned_ink_pct`, `tanks_swapped`, `absorber_delta`, and `clean_sample: (pages_delta == 0)`.
  - Automatically detect **Cascade Swaps** (two swap sessions separated by 0–1 prints) to surface real avoided/incurred cascade costs.
- **Per-channel drop tooltip/details in Activity Log:** Surface the already-stored `channel_drops_pct` on print and cleaning rows so the user can inspect historical ink drops directly in the app.

---

## 6. Phased Implementation Roadmap

- **Phase 0 — Research & Calibration *(In Progress — First Sample Complete!)***
  - [x] Literature check on PRO-300 cleaning groups, 14.4 ml tank capacity, and Fixed Ink Absorber limits.
  - [x] First clean multi-tank swap captured (`2026-12-29`, 5 tanks: **-5.0%/ch across all 10 channels**, **€8.75/flush**).
  - [ ] Capture a future **1-tank** (or 2-tank) swap to verify $F_{\text{base}}$ vs. $F_{\text{per-tank}}$ (until then, clearly label assumption in UI).
- **Phase 1 — Backend Swap Telemetry & Calibration Engine (`database.py` + `api.py`)**
  - Enrich `record_snapshot()` to tag swap sessions, record new-tank priming drop + abandoned ink + absorber delta, and backfill/derive Measurement #1 from existing snapshots (`#17` → `#18`).
  - Add `/api/swap-advisor` endpoint returning calibration stats, measured swap history, projected drain rates, recommended bundle, and a pure helper for evaluating arbitrary user-toggled subsets (What-If).
- **Phase 2 — Ink Levels Page UI (`index.html`, `app.js`, `styles.css`)**
  - Add subtle flush-line & bundle badges to `#ink-rack`.
  - Add the **Next Ink Swap Plan** card with Planning Ahead / Swap Now states, Cost vs. Savings tiles, interactive What-If toggles, post-flush preview, and collapsible Calibration History.
  - Expose per-channel `channel_drops_pct` details in the Spend/Activity Log for historical visibility.
- **Phase 3 — Refinement & Tuning**
  - Automatically fit $F(k) = F_{\text{base}} + k \cdot F_{\text{per-tank}}$ as more swap sizes accumulate.
  - Refine per-channel drain rates $b_i$ using clean print/idle intervals from snapshots.
  - Optional user setting for **Absorber-Life Priority** (*Pure Ink Cost* vs. *Preserve Absorber*).
