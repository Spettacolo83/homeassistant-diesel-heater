"""App-defined backlight choices for each supported controller encoding."""

from __future__ import annotations


def backlight_options(mode: int, reported: int | None) -> dict[int, str]:
    """Keep AA's two wire encodings separate from CBFF's brightness range."""
    if mode == 6:
        return {0: "backlight_off", **{value: str(value) for value in range(1, 11)}}
    if mode not in (2, 4) or reported in (None, 0):
        return {}
    if reported >= 200 and reported != 255:
        return {200: "backlight_off", **{value: str(value - 200) for value in range(201, 209)}}
    return {255: "backlight_off", **{value: str(value) for value in (*range(1, 11), *range(20, 101, 10))}}
