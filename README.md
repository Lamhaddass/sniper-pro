# SNIPER PRO

Created by [Lamhaddass](https://github.com/Lamhaddass). [Official Telegram channel](https://t.me/Sniper_Pro_Signals).

SNIPER PRO is a desktop workspace for market analysis, candle review and opt-in Telegram alerts. The Electron desktop reads chart observations from a locally opened broker session. The Python engine evaluates closed candles and records signal outcomes. Broker orders require the operator.

[العربية الفصحى](docs/USER_GUIDE_AR.md) | [English](docs/USER_GUIDE_EN.md) | [Français](docs/USER_GUIDE_FR.md) | [Español](docs/USER_GUIDE_ES.md)

## Download for Windows

Download **SNIPER-PRO-Setup.exe** from [GitHub Releases](https://github.com/Lamhaddass/sniper-pro/releases/latest).
The Windows x64 installer includes Python, Electron and Pillow. After installing, open **SNIPER PRO Desktop** from the Start menu.
The setup file is unsigned. The release includes its SHA-256 checksum.

## Run from source on Windows

1. Install Python 3.11 or newer and Node.js 22.12 or newer.
2. Run `Setup-Desktop.cmd` to install the Electron runtime.
3. Run `Launch-Desktop.cmd` to start the local engine and desktop.
4. For Telegram image cards, run `Setup-Images.cmd`. Pair your own Telegram bot through the local settings if you want alerts. New Telegram messages follow the installation’s selected interface language. Result edits and cancellation notices use the language stored with the original signal.

For the local web interface only, run `Start-Bot.cmd` and open `http://127.0.0.1:8765/`. On Ubuntu with a graphical session, see `packaging/linux/setup-ubuntu.sh` and `packaging/linux/start-ubuntu.sh`.

## Analysis and outcomes

The Manual M1 policy compares EMA, RSI and MACD on closed candles, applies risk and timeframe checks, and schedules eligible signals for the next minute. The app applies the same DIRECT and conditional GALE 1 schedule to new 1M and 5M alerts. The outcome ledger records DIRECT separately from GALE 1. Prices used for signal outcomes come from observed chart history.

The repository includes `data/synthetic-seed42.csv` for offline examples. With Python and the packaged timezone data, run:

```text
python -m sniper research --csv data/synthetic-seed42.csv --kind synthetic --source "Synthetic seed42" --out reports/demo
```

## Tests

```text
python -m pip install pytest
python -m pytest -q tests
cd desktop
npm ci
node node_modules/electron/install.js
npm test
```

## Web deployment

Import the repository in Vercel with the project root at the repository root. The Vercel configuration serves only `site/`. The Electron workspace and local Python engine run separately on a PC or a VPS with a graphical session.

## Distribution

The source snapshot uses fresh setup with example configuration and synthetic data. Browser profiles, local credentials, account observations, Telegram messages and historical signal logs are kept in the local runtime. Third-party font and timezone notices are distributed with those assets. The project code is licensed under [GPL-3.0-only](LICENSE). See [third-party notices](THIRD_PARTY_NOTICES.md) for bundled components.


