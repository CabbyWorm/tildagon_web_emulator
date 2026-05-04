from sys_colors import hsv_to_rgb
from math import tau, pi

from js import document

NUM_VISIBLE = 12  # outer ring LEDs rendered in the emulator

_led_colors = [(0.0, 0.0, 0.0)] * NUM_VISIBLE


def _render_led(ix):
    """Draw a single LED canvas to reflect its stored colour."""
    if ix < 0 or ix >= NUM_VISIBLE:
        return
    r, g, b = _led_colors[ix]
    el = document.getElementById(f"led{ix}")
    if not el:
        return
    canvas = el.querySelector("canvas")
    if not canvas:
        return
    ctx = canvas.getContext("2d")
    rr = pow(r, 1 / 2.2)
    gg = pow(g, 1 / 2.2)
    bb = pow(b, 1 / 2.2)
    ctx.fillStyle = f"color(srgb {rr} {gg} {bb})"
    ctx.beginPath()
    ctx.arc(10, 10, 10, 0, 2 * pi)
    ctx.fill()
    ctx.closePath()
    canvas.style.display = "block"


def set_rgb(ix, r, g, b):
    if r > 1:
        r /= 255
    if g > 1:
        g /= 255
    if b > 1:
        b /= 255
    r = min(1.0, max(0.0, r))
    g = min(1.0, max(0.0, g))
    b = min(1.0, max(0.0, b))
    if 0 <= ix < NUM_VISIBLE:
        _led_colors[ix] = (r, g, b)
        _render_led(ix)


def get_rgb(ix):
    if 0 <= ix < NUM_VISIBLE:
        r, g, b = _led_colors[ix]
        return int(r * 255), int(g * 255), int(b * 255)
    return 0, 0, 0


def get_steady():
    return False


def set_all_rgb(r, g, b):
    for i in range(NUM_VISIBLE):
        set_rgb(i, r, g, b)


def set_hsv(ix, h, s, v):
    set_rgb(ix, *hsv_to_rgb(h / 360 * tau, s, v))


def set_all_hsv(h, s, v):
    for i in range(40):
        set_hsv(i, h, s, v)


def set_slew_rate(b):
    pass


def get_slew_rate():
    return 255


def update():
    pass


def set_auto_update(b):
    pass


def set_brightness(b):
    pass


def set_gamma(r, g, b):
    pass
