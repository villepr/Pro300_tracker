# Canon PRO-300 Ink & Cost Tracker

A lightweight Windows desktop & system tray app for tracking **Canon imagePROGRAF PRO-300** printing costs and minimizing wasted ink during cartridge replacements.

## Main Features

### 1. Ink & Paper Cost Tracking
Tracks real printing costs across rolling **6-month**, **12-month**, **24-month**, and **All Time** periods with prorated monthly ink spend, cost per print, paper usage, and CSV export. Runs silently in the Windows system tray to log Canon Professional Print & Layout jobs, cartridge swaps, cleaning cycles, and external (phone/Mac) prints automatically.

![Spend and Activity Log](assets/screenshots/spend.png)

### 2. Minimizing Ink Tank Swap Waste
Replacing a PFI-300 cartridge triggers a heavy all-channel flush cycle (~5% across all 10 tanks). The **Ink Tanks** tab pairs live 10-channel levels (1% resolution) and Fixed Ink Absorber status with the **Next Ink Swap Plan**:
- **Smart bundle recommendations** that avoid cascade and stranded-tank flushes, showing upfront switch cost vs. forfeited ink and estimated net savings.
- **Interactive What-If table** to toggle cartridges on/off and preview post-flush tank levels before opening the cover.
- **Automatic flush calibration** from clean measured swaps (tracking unchanged-channel drops, new-tank priming drops, and absorber impact).

![Ink Tanks and Next Ink Swap Plan](assets/screenshots/ink-tanks.png)

## Other Features
- **mDNS Auto-Discovery:** Finds your PRO-300 on the local network automatically over SNMP v1.
- **Per-Tank & Per-Paper Pricing:** Default or per-tank prices with a multipack calculator, editable swap history, and auto-synced Canon/custom paper profiles sorted by usage.
- **Idle Nozzle Check Reminder:** Optional daily tray/toast reminder (7 days recommended) with one-click Nozzle Check logging.
- **Private & Local:** All settings and history stay offline in `%LOCALAPPDATA%\PRO300-Tracker\` (overrideable via `PRO300_TRACKER_DATA_DIR`).

## Requirements
- Windows 10 or 11 (uses built-in Microsoft Edge app window)
- Canon imagePROGRAF PRO-300 on your local network (SNMP v1 enabled)
- *(Optional)* Canon Professional Print & Layout & Canon Media Configuration Tool for automatic print and custom paper profile sync
- *(From source only)* Python 3.11+

## Quick Start

### Standalone Executable (Recommended)
1. Download **`PRO300-Tracker.exe`** from **GitHub Releases** into its own folder (no Python installation required).
2. Double-click **`PRO300-Tracker.exe`** — it starts silently in the Windows system tray and opens the dashboard.
3. Right-click the tray icon to open the window, poll manually, enable **Start with Windows**, or quit. Your database is stored in `%LOCALAPPDATA%\PRO300-Tracker\` so moving or upgrading the executable keeps your history intact.

### Run from Source
```powershell
git clone <repo-url>
cd printercosts
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
.\.venv\Scripts\pythonw.exe run.py --tray
```

### Build the Standalone `.exe`
```powershell
.\.venv\Scripts\pip.exe install pyinstaller
.\.venv\Scripts\python.exe build_exe.py
```
The compiled executable is written to `dist/PRO300-Tracker.exe`.

> **First run:** Click **Poll Printer** (or open **Settings → Auto-Discover**) to detect your PRO-300 automatically, then review your currency, ink, and paper prices in **Settings**. Open **Info** anytime to see background polling intervals, data paths, and memory usage.

## License
This project is licensed under the [MIT License](LICENSE).

*Coding done with Gemini and Antigravity.*

If you find this app useful, sponsor a Coke for me through the **Sponsor** button (or [on Ko-fi](https://ko-fi.com/villepohjanheimo)).
