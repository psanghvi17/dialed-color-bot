"""
Automate Dialed.gg color challenges with Playwright.

The script joins a challenge, reads the memorize color, converts it to the
game's HSB format, and applies the matching values to the picker.
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from dataclasses import dataclass

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import sync_playwright

CHALLENGE_NAME_INPUT = "#challenge-name-input"
CHALLENGE_GO = "#challenge-go"
MEMORIZE_ACTIVE = "#memorize-screen.active"
MEMORIZE_SWATCH = "#memorize-color"
PICKER_ACTIVE = "#picker-screen.active"
H_STRIP = "#h-strip"
S_STRIP = "#s-strip"
B_STRIP = "#b-strip"
PICKER_GO = "#picker-go"
PICKER_VALUES = "#picker-values"
RESULT_SCREEN = "#result-screen.active"
RESULT_TOP_HSB = "#result-top-hsb"
RESULT_BOTTOM_HSB = "#result-bottom-hsb"
RESULT_SCORE_INT = "#result-score .score-int"
RESULT_SCORE_DEC = "#result-score .score-dec"
RESULT_GO = "#result-go"
TOTAL_SCREEN = "#total-screen.active"
CHALLENGE_RESULT_SCREEN = "#challenge-result-screen.active"
NAME_PROMPT_OVERLAY = "#name-prompt-overlay.active"

SCORE_ANIM_WAIT_MS = 4500
PAUSE_BEFORE_NEXT_MS = 500
PICKER_STRIP_SETTLE_MS = 600


@dataclass(frozen=True)
class IdentifiedColor:
    rgb: tuple[int, int, int]
    hex: str
    hsb: tuple[int, int, int]


@dataclass(frozen=True)
class RoundOutcome:
    round_index: int
    target: IdentifiedColor
    picker_readout: str
    result_your_hsb: str
    result_original_hsb: str
    score: str


@dataclass(frozen=True)
class GameOutcome:
    rounds: tuple[RoundOutcome, ...]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Automate a Dialed.gg color challenge.")
    parser.add_argument(
        "--url",
        default="https://dialed.gg/?c=R2W5UY",
        help="Challenge URL to open.",
    )
    parser.add_argument(
        "--player-name",
        default="Pranay",
        help="Name submitted into the challenge prompt.",
    )
    parser.add_argument(
        "--rounds",
        type=int,
        default=5,
        help="Maximum rounds to attempt before stopping.",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Run Chromium in headless mode.",
    )
    parser.add_argument(
        "--exit-after",
        action="store_true",
        help="Close the browser immediately after automation completes.",
    )
    return parser.parse_args()


def parse_rgb(css: str) -> tuple[int, int, int]:
    match = re.match(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)", css.strip())
    if not match:
        raise ValueError(f"Could not parse color: {css!r}")
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def rgb_to_hex(r: int, g: int, b: int) -> str:
    return f"#{r:02x}{g:02x}{b:02x}"


def rgb_to_hsb_game(r: int, g: int, b: int) -> tuple[int, int, int]:
    r_f, g_f, b_f = r / 255.0, g / 255.0, b / 255.0
    c_max = max(r_f, g_f, b_f)
    c_min = min(r_f, g_f, b_f)
    delta = c_max - c_min
    brightness_pct = round(c_max * 100)

    if delta < 1e-9:
        return 0, 0, brightness_pct

    saturation_pct = round((delta / c_max) * 100)
    if c_max == r_f:
        hue = 60 * (((g_f - b_f) / delta) % 6)
    elif c_max == g_f:
        hue = 60 * (((b_f - r_f) / delta) + 2)
    else:
        hue = 60 * (((r_f - g_f) / delta) + 4)

    if hue < 0:
        hue += 360
    return round(hue) % 360, saturation_pct, brightness_pct


def parse_picker_hsb_line(text: str) -> tuple[int, int, int]:
    match = re.match(r"H(\d+)\s+S(\d+)\s+B(\d+)", text.strip())
    if not match:
        raise ValueError(f"Could not parse picker line: {text!r}")
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def read_memorize_color(page) -> IdentifiedColor:
    css = page.eval_on_selector(MEMORIZE_SWATCH, "el => getComputedStyle(el).backgroundColor")
    r, g, b = parse_rgb(css)
    h, s, brightness = rgb_to_hsb_game(r, g, b)
    return IdentifiedColor(rgb=(r, g, b), hex=rgb_to_hex(r, g, b), hsb=(h, s, brightness))


def click_vertical_strip(page, selector: str, value: float, max_value: float, *, invert: bool) -> None:
    locator = page.locator(selector).first
    locator.wait_for(state="visible", timeout=15_000)
    box = locator.bounding_box()
    if not box:
        raise RuntimeError(f"No bounding box for {selector}")

    height_px = box["height"]
    width_px = box["width"]
    if height_px <= 0 or width_px <= 0:
        raise RuntimeError(f"Strip {selector} has zero size")

    ratio_y = 1.0 - (value / max_value) if invert else value / max_value
    ratio_y = max(0.0, min(1.0, ratio_y))

    inset = min(6.0, max(2.0, width_px * 0.12))
    x = box["x"] + inset
    y_raw = box["y"] + ratio_y * height_px
    y = max(box["y"] + 2.0, min(box["y"] + height_px - 2.0, y_raw))
    page.mouse.click(x, y)


def wait_after_final_result_go(page, timeout_ms: int = 30_000) -> None:
    deadline = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < deadline:
        for selector in (TOTAL_SCREEN, CHALLENGE_RESULT_SCREEN, NAME_PROMPT_OVERLAY):
            try:
                if page.locator(selector).is_visible():
                    return
            except PlaywrightError:
                pass
        page.wait_for_timeout(150)
    raise PlaywrightTimeout("No post-game screen appeared after the final Next click.")


def wait_next_memorize_or_game_over(page, timeout_ms: int = 30_000) -> str:
    deadline = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < deadline:
        if page.locator(TOTAL_SCREEN).is_visible():
            return "total"
        if page.locator(MEMORIZE_ACTIVE).is_visible():
            return "memorize"
        page.wait_for_timeout(150)
    raise PlaywrightTimeout("Neither the next memorize round nor the total screen appeared.")


def apply_hsb_to_picker(page, h: int, s: int, brightness: int) -> None:
    h = max(0, min(360, h))
    s = max(0, min(100, s))
    brightness = max(0, min(100, brightness))

    page.locator(PICKER_ACTIVE).wait_for(state="visible", timeout=20_000)
    page.wait_for_timeout(PICKER_STRIP_SETTLE_MS)
    page.mouse.up()
    page.wait_for_timeout(50)

    def click_all() -> None:
        click_vertical_strip(page, H_STRIP, float(h), 360.0, invert=False)
        click_vertical_strip(page, S_STRIP, float(s), 100.0, invert=True)
        click_vertical_strip(page, B_STRIP, float(brightness), 100.0, invert=True)

    click_all()
    page.wait_for_timeout(120)
    page.locator(PICKER_VALUES).wait_for(state="visible", timeout=5_000)

    for _ in range(3):
        try:
            picker_h, picker_s, picker_b = parse_picker_hsb_line(page.locator(PICKER_VALUES).inner_text())
        except ValueError:
            break

        hue_wrap = min(abs(picker_h - h), abs(picker_h - (h - 360)), abs(picker_h - (h + 360)))
        if hue_wrap <= 1 and abs(picker_s - s) <= 1 and abs(picker_b - brightness) <= 1:
            break

        if hue_wrap > 1:
            click_vertical_strip(page, H_STRIP, float(h), 360.0, invert=False)
        if abs(picker_s - s) > 1:
            click_vertical_strip(page, S_STRIP, float(s), 100.0, invert=True)
        if abs(picker_b - brightness) > 1:
            click_vertical_strip(page, B_STRIP, float(brightness), 100.0, invert=True)
        page.wait_for_timeout(100)


def run_full_game(*, game_url: str, player_name: str, rounds: int, headless: bool, keep_browser_open: bool) -> GameOutcome:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=headless)
        page = browser.new_page(viewport={"width": 1280, "height": 800})

        try:
            page.goto(game_url, wait_until="networkidle", timeout=60_000)

            page.locator(CHALLENGE_NAME_INPUT).wait_for(state="visible", timeout=30_000)
            page.locator(CHALLENGE_NAME_INPUT).fill(player_name)
            page.locator(CHALLENGE_GO).wait_for(state="visible", timeout=10_000)
            page.click(CHALLENGE_GO)

            outcomes: list[RoundOutcome] = []
            round_index = 0

            while round_index < rounds:
                round_index += 1
                page.locator(MEMORIZE_ACTIVE).wait_for(state="visible", timeout=30_000)
                page.locator(MEMORIZE_SWATCH).wait_for(state="visible", timeout=5_000)
                target = read_memorize_color(page)

                page.locator(PICKER_ACTIVE).wait_for(state="visible", timeout=25_000)
                h, s, brightness = target.hsb
                apply_hsb_to_picker(page, h, s, brightness)
                picker_readout = page.locator(PICKER_VALUES).inner_text()

                page.click(PICKER_GO)
                page.locator(RESULT_SCREEN).wait_for(state="visible", timeout=15_000)
                page.wait_for_timeout(SCORE_ANIM_WAIT_MS)

                score = f"{page.locator(RESULT_SCORE_INT).inner_text()}.{page.locator(RESULT_SCORE_DEC).inner_text()}"
                outcomes.append(
                    RoundOutcome(
                        round_index=round_index,
                        target=target,
                        picker_readout=picker_readout.strip(),
                        result_your_hsb=page.locator(RESULT_TOP_HSB).inner_text().strip(),
                        result_original_hsb=page.locator(RESULT_BOTTOM_HSB).inner_text().strip(),
                        score=score,
                    )
                )

                page.wait_for_timeout(PAUSE_BEFORE_NEXT_MS)
                page.locator(RESULT_GO).wait_for(state="visible", timeout=10_000)
                page.click(RESULT_GO)

                if round_index >= rounds:
                    wait_after_final_result_go(page)
                    break

                if wait_next_memorize_or_game_over(page) == "total":
                    break

            game_outcome = GameOutcome(rounds=tuple(outcomes))
        except BaseException:
            if browser.is_connected():
                browser.close()
            raise

        print_game_summary(game_outcome)

        if keep_browser_open:
            print("\nAutomation finished. Close the browser window when you are done.", flush=True)
            try:
                while browser.is_connected():
                    try:
                        page.wait_for_timeout(500)
                    except PlaywrightError:
                        break
            except PlaywrightError:
                pass

        if browser.is_connected():
            browser.close()
        return game_outcome


def print_game_summary(game: GameOutcome) -> None:
    total = 0.0
    for outcome in game.rounds:
        r, g, b = outcome.target.rgb
        h, s, brightness = outcome.target.hsb
        try:
            total += float(outcome.score)
        except ValueError:
            pass

        print(f"\n======== Round {outcome.round_index} ========")
        print("--- Memorize swatch -> HSB used ---")
        print(f"RGB: rgb({r}, {g}, {b}) | Hex: {outcome.target.hex} | H{h} S{s} B{brightness}")
        print(f"Picker UI: {outcome.picker_readout}")
        print("--- Result ---")
        print(f"Your pick: {outcome.result_your_hsb}")
        print(f"Original:  {outcome.result_original_hsb}")
        print(f"Round score: {outcome.score} / 10")

    played = len(game.rounds)
    print(f"\n--- Total (sum of {played} round(s)) ~ {total:.2f} / {played * 10} ---")


def main() -> None:
    args = parse_args()
    keep_browser_open = not args.headless and not args.exit_after

    try:
        run_full_game(
            game_url=args.url,
            player_name=args.player_name,
            rounds=args.rounds,
            headless=args.headless,
            keep_browser_open=keep_browser_open,
        )
    except PlaywrightTimeout as exc:
        print("Timed out waiting for the game UI:", exc, file=sys.stderr)
        sys.exit(1)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
