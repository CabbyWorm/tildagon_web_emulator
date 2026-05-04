"""Stub OTA module for the web emulator — real OTA requires hardware."""
import asyncio
from app import App
from events.input import BUTTON_TYPES, ButtonDownEvent
from system.eventbus import eventbus
from system.scheduler.events import RequestStopAppEvent


class OtaUpdate(App):
    def __init__(self):
        super().__init__()
        eventbus.on(ButtonDownEvent, self._handle_button, self)

    def _handle_button(self, event):
        if BUTTON_TYPES["CANCEL"] in event.button:
            eventbus.remove(self._handle_button, self)
            eventbus.emit(RequestStopAppEvent(self))

    async def run(self, render_update):
        await render_update()
        while True:
            await asyncio.sleep(0.1)

    def draw(self, ctx):
        ctx.save()
        ctx.rgb(0, 0, 0).rectangle(-120, -120, 240, 240).fill()
        ctx.rgb(1, 1, 1)
        ctx.font_size = 18
        ctx.text_align = ctx.CENTER
        ctx.text_baseline = ctx.MIDDLE
        ctx.move_to(0, -10).text("OTA not available")
        ctx.font_size = 14
        ctx.rgb(0.6, 0.6, 0.6)
        ctx.move_to(0, 15).text("in web emulator")
        ctx.restore()
