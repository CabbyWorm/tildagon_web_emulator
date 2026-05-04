# Fake IMU module for the web emulator.
# Reads state directly from JS window.tildagonIMU on each call,
# so UI sliders and JS API calls are reflected immediately.

def acc_read():
    try:
        from js import window
        acc = window.tildagonIMU.getAccel()
        return (acc.x, acc.y, acc.z)
    except Exception:
        return (0.0, 0.0, 9.81)


def gyro_read():
    try:
        from js import window
        gyro = window.tildagonIMU.getGyro()
        return (gyro.x, gyro.y, gyro.z)
    except Exception:
        return (0.0, 0.0, 0.0)


def pressure_read():
    try:
        from js import window
        p = window.tildagonIMU.getPressure()
        return (p.pressure, p.temperature)
    except Exception:
        return (101325.0, 25.0)


def step_counter_read():
    try:
        from js import window
        return int(window.tildagonIMU.getSteps())
    except Exception:
        return 0
