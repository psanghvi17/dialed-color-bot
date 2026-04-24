# Dialed Color Bot

`dialed-color-bot` automates Dialed.gg color challenges with Playwright. It joins a challenge, reads the memorize swatch directly from the page, converts that value into the game's HSB system, and submits a matching picker selection across rounds.

## Highlights
- Automates challenge join flow and round progression
- Reads the live target color from the page instead of hardcoding values
- Converts RGB to the HSB format used by the game UI
- Prints round-by-round results and total score summary

## Tech
- Python
- Playwright

## Setup
```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium
```

## Usage
```bash
python dialed_color_bot.py --url "https://dialed.gg/?c=R2W5UY" --player-name "Pranay"
```

Useful flags:
- `--headless`
- `--exit-after`
- `--rounds 5`

## Why This Repo
This project shows browser automation, DOM-driven state extraction, UI interaction logic, and practical scripting for a real web workflow.
