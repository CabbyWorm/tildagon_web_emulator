# Fake power module for the web emulator.
# Reads battery voltage from the UI slider via js.window.tildagonBattery.


def _vbat():
    try:
        from js import window
        return window.tildagonBattery.getVoltage()
    except Exception:
        return 3.8


def Off():
    return


def BatteryChargeState():
    return "Not Charging"


def BatteryLevel():
    v = _vbat()
    # Map 3.0-4.2V to 0-100%
    return max(0.0, min(100.0, (v - 3.0) / 1.2 * 100.0))


def Enable5V():
    return


def Fault():
    return {"Charge": "Normal", "Battery": "Normal", "Boost": "Normal"}


def SupplyCapabilities():
    return [("fixed", 3000, 5)]


def Icharge():
    return 0.0


def Vbat():
    return _vbat()


def Vin():
    return 5.0


def Vsys():
    return 4.2
