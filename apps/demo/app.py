import app
import math
import time
from events.input import ButtonDownEvent, BUTTON_TYPES
from system.eventbus import eventbus


class DemoApp(app.App):
    def __init__(self):
        super().__init__()
        self.color_phase = 0
        eventbus.on(ButtonDownEvent, self._handle_button, self)

    def update(self, delta):
        self.color_phase += delta * 0.001
        return True

    def draw(self, ctx):
        ctx.save()
        # Clear background
        ctx.rgb(0, 0, 0).rectangle(-120, -120, 240, 240).fill()

        # Draw a rotating colored circle
        r = 0.5 + 0.5 * math.sin(self.color_phase)
        g = 0.5 + 0.5 * math.sin(self.color_phase + 2.094)
        b = 0.5 + 0.5 * math.sin(self.color_phase + 4.189)
        ctx.rgb(r, g, b)
        ctx.arc(0, 0, 60, 0, 2 * math.pi, 0).fill()

        # Draw text
        ctx.rgb(1, 1, 1)
        ctx.font_size = 24
        ctx.text_align = ctx.CENTER
        ctx.text_baseline = ctx.MIDDLE
        ctx.move_to(0, -90).text("Demo App")

        ctx.font_size = 16
        ctx.move_to(0, 90).text("Press F to exit")

        ctx.restore()
        self.draw_overlays(ctx)

    def _handle_button(self, event: ButtonDownEvent):
        if BUTTON_TYPES["CANCEL"] in event.button:
            self.minimise()


__app_export__ = DemoApp
