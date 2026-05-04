import asyncio
import app
import time
from events.input import ButtonDownEvent, BUTTON_TYPES
from system.eventbus import eventbus


class HWTestApp(app.App):
    def __init__(self):
        super().__init__()
        self.page = 0
        self.pages = 3
        eventbus.on(ButtonDownEvent, self._handle_button, self)

    async def run(self, render_update):
        await render_update()
        while True:
            self.update(0)
            await render_update()
            await asyncio.sleep(0.1)

    def update(self, delta):
        return True

    def draw(self, ctx):
        ctx.save()
        ctx.rgb(0, 0, 0).rectangle(-120, -120, 240, 240).fill()

        if self.page == 0:
            self._draw_imu(ctx)
        elif self.page == 1:
            self._draw_power(ctx)
        elif self.page == 2:
            self._draw_net(ctx)

        # Page indicator
        ctx.rgb(0.4, 0.4, 0.4)
        ctx.font_size = 14
        ctx.text_align = ctx.CENTER
        ctx.text_baseline = ctx.BOTTOM
        ctx.move_to(0, 115).text(f"< page {self.page+1}/{self.pages} >")

        ctx.restore()
        self.draw_overlays(ctx)

    def _draw_imu(self, ctx):
        ctx.rgb(0.3, 0.8, 1.0)
        ctx.font_size = 18
        ctx.text_align = ctx.CENTER
        ctx.text_baseline = ctx.TOP
        ctx.move_to(0, -105).text("IMU")

        try:
            import imu
            ax, ay, az = imu.acc_read()
            gx, gy, gz = imu.gyro_read()
            pr, temp = imu.pressure_read()
            steps = imu.step_counter_read()
        except Exception as e:
            ctx.rgb(1, 0.3, 0.3)
            ctx.font_size = 14
            ctx.move_to(0, 0).text(f"Error: {e}")
            return

        ctx.font_size = 15
        ctx.text_align = ctx.LEFT
        y = -75
        gap = 22

        ctx.rgb(1, 1, 0.5)
        ctx.move_to(-100, y).text("Accelerometer (m/s2)")
        y += gap
        ctx.rgb(1, 1, 1)
        ctx.move_to(-100, y).text(f"  X: {ax:+.2f}")
        y += gap - 4
        ctx.move_to(-100, y).text(f"  Y: {ay:+.2f}")
        y += gap - 4
        ctx.move_to(-100, y).text(f"  Z: {az:+.2f}")
        y += gap + 4

        ctx.rgb(1, 0.5, 1)
        ctx.move_to(-100, y).text("Gyroscope (deg/s)")
        y += gap
        ctx.rgb(1, 1, 1)
        ctx.move_to(-100, y).text(f"  X: {gx:+.1f}")
        y += gap - 4
        ctx.move_to(-100, y).text(f"  Y: {gy:+.1f}")
        y += gap - 4
        ctx.move_to(-100, y).text(f"  Z: {gz:+.1f}")
        y += gap + 4

        ctx.rgb(0.5, 1, 0.5)
        ctx.move_to(-100, y).text(f"Steps: {steps}")
        y += gap
        ctx.move_to(-100, y).text(f"Pressure: {pr:.0f} Pa")
        y += gap - 4
        ctx.move_to(-100, y).text(f"Temp: {temp:.1f} C")

    def _draw_power(self, ctx):
        ctx.rgb(1.0, 0.8, 0.2)
        ctx.font_size = 18
        ctx.text_align = ctx.CENTER
        ctx.text_baseline = ctx.TOP
        ctx.move_to(0, -105).text("POWER")

        try:
            import power
        except Exception as e:
            ctx.rgb(1, 0.3, 0.3)
            ctx.font_size = 14
            ctx.move_to(0, 0).text(f"Error: {e}")
            return

        ctx.font_size = 15
        ctx.text_align = ctx.LEFT
        y = -65
        gap = 24

        items = [
            ("Vbat", f"{power.Vbat():.2f} V"),
            ("Vin", f"{power.Vin():.2f} V"),
            ("Vsys", f"{power.Vsys():.2f} V"),
            ("Level", f"{power.BatteryLevel():.1f} %"),
            ("Charge", f"{power.BatteryChargeState()}"),
            ("Icharge", f"{power.Icharge():.1f} mA"),
            ("Fault", f"{power.Fault()}"),
        ]

        for label, value in items:
            ctx.rgb(0.6, 0.6, 0.6)
            ctx.move_to(-100, y).text(f"{label}:")
            ctx.rgb(1, 1, 1)
            ctx.text_align = ctx.RIGHT
            ctx.move_to(100, y).text(value)
            ctx.text_align = ctx.LEFT
            y += gap

    def _draw_net(self, ctx):
        ctx.rgb(0.3, 1.0, 0.5)
        ctx.font_size = 18
        ctx.text_align = ctx.CENTER
        ctx.text_baseline = ctx.TOP
        ctx.move_to(0, -105).text("NETWORK")

        try:
            import network
            wlan = network.WLAN(network.STA_IF)
        except Exception as e:
            ctx.rgb(1, 0.3, 0.3)
            ctx.font_size = 14
            ctx.move_to(0, 0).text(f"Error: {e}")
            return

        ctx.font_size = 15
        ctx.text_align = ctx.LEFT
        y = -65
        gap = 24

        connected = wlan.isconnected()
        active = wlan.active()
        status = wlan.status()
        ip = wlan.ifconfig()[0] if connected else "N/A"
        ssid = wlan.config("essid") or "N/A"

        items = [
            ("Active", str(active)),
            ("Connected", str(connected)),
            ("Status", str(status)),
            ("SSID", ssid),
            ("IP", ip),
        ]

        for label, value in items:
            ctx.rgb(0.6, 0.6, 0.6)
            ctx.move_to(-100, y).text(f"{label}:")
            ctx.rgb(1, 1, 1) if value != "False" else ctx.rgb(1, 0.4, 0.4)
            ctx.text_align = ctx.RIGHT
            ctx.move_to(100, y).text(value)
            ctx.text_align = ctx.LEFT
            y += gap

        # ADC battery reading
        y += 10
        try:
            from machine import ADC, Pin
            adc = ADC(Pin(4), atten=ADC.ATTN_11DB)
            uv = adc.read_uv()
            ctx.rgb(0.6, 0.6, 0.6)
            ctx.move_to(-100, y).text("ADC uV:")
            ctx.rgb(1, 1, 1)
            ctx.text_align = ctx.RIGHT
            ctx.move_to(100, y).text(f"{uv}")
            ctx.text_align = ctx.LEFT
        except Exception as e:
            ctx.rgb(1, 0.4, 0.4)
            ctx.move_to(-100, y).text(f"ADC err: {e}")

    def _handle_button(self, event: ButtonDownEvent):
        if BUTTON_TYPES["CANCEL"] in event.button:
            self.minimise()
        elif BUTTON_TYPES["RIGHT"] in event.button:
            self.page = (self.page + 1) % self.pages
        elif BUTTON_TYPES["LEFT"] in event.button:
            self.page = (self.page - 1) % self.pages


__app_export__ = HWTestApp
