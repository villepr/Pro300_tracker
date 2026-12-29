# Canon PRO-300 Ink & Cost Tracker

A lightweight Windows desktop & system tray app for tracking **Canon imagePROGRAF PRO-300** ink levels, cartridge replacements, cleaning cycles, paper usage, and real printing costs.

![Spend and Activity Log](assets/screenshots/spend.png)

## Features
- **Live 10-Channel Ink Tanks:** Auto-discovers your PRO-300 over the local network (mDNS) and tracks all 10 PFI-300 tanks (1% resolution), the Fixed Ink Absorber, and time since your last print and cleaning cycle.
- **Smart Swap Planner & Flush Calibration:** On the **Ink Tanks** tab, the **Next Ink Swap Plan** recommends which low cartridges to bundle in a single cover-open swap to avoid cascade or stranded-tank cleaning cycles. Calibrates automatically from clean measured swaps (tracking unchanged-channel drops, new-tank priming drops, and absorber impact), shows upfront switch cost vs. forfeited ink and estimated net savings, and includes interactive What-If toggles and a post-flush levels preview.
- **Prorated Monthly Spend & Cost per Print:** Rolling **6-month**, **12-month**, **24-month**, and **All Time** spend views with prorated monthly ink costs and CSV export.
- **Automatic Print & Cleaning Cycle Tracking:** Runs silently in the Windows system tray, logging Canon Professional Print & Layout jobs, cartridge swaps, cleaning cycles, and external (phone/Mac) prints automatically.
- **Optional Idle Print Reminder:** Enable a customizable daily tray reminder to run Canon's built-in Nozzle Check (7 days recommended by Canon and expert users to prevent pigment settling).
- **Per-Tank & Per-Paper Pricing:** Set default or per-tank cartridge prices (with a multipack calculator and editable history) and auto-sync Canon & custom paper profiles sorted by usage.
- **Private & Local:** All personal settings and history stay offline in `%LOCALAPPDATA%\PRO300-Tracker\` (overrideable via `PRO300_TRACKER_DATA_DIR`).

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
