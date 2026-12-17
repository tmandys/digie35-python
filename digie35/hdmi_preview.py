"""One MJPEG reader feeding the shared preview buffer; never decode live JPEGs."""
import io
import datetime
import math
import time
from pathlib import Path
import logging
import socket
import threading
import urllib.request
from PIL import Image, ImageDraw, ImageFont

_FONT = ImageFont.load_default()


class SystemStatus:
    """Small cached Linux status snapshot shared by all preview clients."""
    def __init__(self):
        self._next_read = 0
        self._values = (None, None)
        self._lock = threading.Lock()

    def read(self):
        with self._lock:
            now = time.monotonic()
            if now >= self._next_read:
                temperature = uptime = None
                try:
                    temperature = float(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) / 1000
                    if not math.isfinite(temperature):
                        temperature = None
                except (OSError, ValueError):
                    pass
                try:
                    uptime = max(0, int(float(Path("/proc/uptime").read_text().split()[0])))
                except (OSError, ValueError, IndexError, OverflowError):
                    pass
                self._values = temperature, uptime
                self._next_read = now + 5
            return self._values


_STATUS = SystemStatus()


def placeholder(message, version="", ip_address=None, machine_model="Raspberry Pi", hardware_info=None):
    temperature, uptime = _STATUS.read()
    uptime_label = ""
    if uptime is not None:
        days, remainder = divmod(uptime, 86400)
        hours, remainder = divmod(remainder, 3600)
        uptime_label = " | Up %dd %02d:%02d" % (days, hours, remainder // 60)
    image = Image.new("RGB", (640, 360), "#202020")
    draw = ImageDraw.Draw(image)
    colors = ("#bbbbbb", "#bbbb00", "#00bbbb", "#00bb00", "#bb00bb", "#bb0000", "#0000bb")
    for i, color in enumerate(colors):
        draw.rectangle((i * 640 // 7, 0, (i + 1) * 640 // 7, 245), fill=color)
    now = datetime.datetime.now().astimezone()
    cx, cy, radius = 320, 123, 108
    draw.ellipse((cx-radius-3, cy-radius-3, cx+radius+3, cy+radius+3), fill="#101010")
    draw.ellipse((cx-radius, cy-radius, cx+radius, cy+radius), fill="#f2efdf", outline="black", width=2)

    def point(turn, length):
        angle = turn * 2 * math.pi - math.pi / 2
        return (round(cx + math.cos(angle) * length), round(cy + math.sin(angle) * length))

    for tick in range(60):
        major = tick % 5 == 0
        draw.line((point(tick / 60, radius - (14 if major else 7)),
                   point(tick / 60, radius - 4)), fill="#202020", width=3 if major else 1)
    for hour in range(1, 13):
        x, y = point(hour / 12, radius - 26)
        label = str(hour)
        box = draw.textbbox((0, 0), label, font=_FONT)
        draw.text((x - (box[2] - box[0]) / 2, y - (box[3] - box[1]) / 2 - box[1]), label, fill="black", font=_FONT)
    draw.line(((cx, cy), point((now.hour % 12 + now.minute / 60) / 12, 54)), fill="#101010", width=7)
    draw.line(((cx, cy), point((now.minute + now.second / 60) / 60, 79)), fill="#101010", width=4)
    draw.line((point(now.second / 60, -18), point(now.second / 60, 88)), fill="#b01818", width=2)
    draw.ellipse((cx-5, cy-5, cx+5, cy+5), fill="#101010")
    hardware = hardware_info or {}
    hw_version = hardware.get("version")
    if isinstance(hw_version, int):
        hw_version = "%d.%02d" % divmod(hw_version, 100)
    details = []
    if hw_version is not None:
        details.append("HW: %s" % hw_version)
    if hardware.get("serial_number") is not None:
        details.append("S/N: %s" % hardware["serial_number"])
    hw_label = " (%s)" % ", ".join(details) if details else ""
    info = "DIGIE35%s%s | %s %s | %s" % (
        (" v" + version) if version else "", hw_label, socket.gethostname(),
        ip_address or "localhost", now.strftime("%Y-%m-%d %H:%M:%S"))
    for y, text, color in ((276, info, "#d9c99b"),
                            (300, "NO SIGNAL - " + message + uptime_label, "white")):
        box = draw.textbbox((0, 0), text, font=_FONT)
        strip = Image.new("RGBA", (max(1, box[2]-box[0]), max(1, box[3]-box[1])))
        ImageDraw.Draw(strip).text((-box[0], -box[1]), text, fill=color, font=_FONT)
        if strip.width > 592:
            strip = strip.resize((592, strip.height), Image.Resampling.LANCZOS)
        image.paste(strip, (24, y), strip)
    # Keep the clock and labels intact inside a 35 mm film-style frame.
    film = Image.new("RGB", (640, 360), "#241b12")
    film_draw = ImageDraw.Draw(film)
    film_draw.rectangle((58, 31, 581, 328), fill="#090909")
    film.paste(image.resize((512, 288), Image.Resampling.LANCZOS), (64, 36))
    for x in range(18, 640, 50):
        for y in (7, 334):
            film_draw.rounded_rectangle((x, y, x + 27, y + 18), radius=3,
                                        fill="#eee9d9", outline="#120e09", width=1)
    # CPU thermometer: fixed 0..100 C scale, independent of clock rendering.
    film_draw.text((594, 81), "CPU", fill="#c79b52", font=_FONT)
    film_draw.rounded_rectangle((601, 105, 615, 229), radius=7,
                                fill="#eee9d9", outline="#120e09", width=2)
    film_draw.ellipse((595, 220, 621, 246), fill="#eee9d9", outline="#120e09", width=2)
    for value in range(0, 101, 20):
        y = 225 - round(value * 1.14)
        film_draw.line((617, y, 623, y), fill="#c79b52")
    if temperature is not None:
        top = 225 - round(min(100, max(0, temperature)) * 1.14)
        film_draw.rectangle((605, top, 611, 233), fill="#b01818")
        film_draw.ellipse((600, 225, 616, 241), fill="#b01818")
    label = "%.1f C" % temperature if temperature is not None else "-- C"
    box = film_draw.textbbox((0, 0), label, font=_FONT)
    film_draw.text((608 - (box[2]-box[0]) // 2, 257), label, fill="#c79b52", font=_FONT)
    label = "Powered by " + machine_model
    box = film_draw.textbbox((0, 0), label, font=_FONT)
    vertical = Image.new("RGBA", (box[2]-box[0], box[3]-box[1]))
    ImageDraw.Draw(vertical).text((-box[0], -box[1]), label, fill="#c79b52", font=_FONT)
    vertical = vertical.transpose(Image.Transpose.ROTATE_90)
    film.paste(vertical, (31 - vertical.width // 2, (360 - vertical.height) // 2), vertical)
    image = film
    output = io.BytesIO()
    image.save(output, format="JPEG", quality=75)
    return output.getvalue()


def jpeg_frames(response):
    """Read bounded multipart headers and Content-Length-delimited JPEGs."""
    while True:
        line = response.readline(8193)
        if not line:
            raise EOFError("HDMI stream ended")
        if len(line) > 8192:
            raise ValueError("Oversized multipart line")
        if not line.startswith(b"--"):
            continue
        headers = {}
        for _ in range(32):
            line = response.readline(8193)
            if not line or len(line) > 8192:
                raise ValueError("Invalid multipart header")
            if line in (b"\r\n", b"\n"):
                break
            key, _, value = line.partition(b":")
            headers[key.strip().lower()] = value.strip()
        else:
            raise ValueError("Too many multipart headers")
        length = int(headers.get(b"content-length", b"0"))
        if not 0 < length <= 16 * 1024 * 1024:
            raise ValueError("Invalid JPEG size")
        frame = response.read(length)
        if len(frame) != length:
            raise EOFError("Incomplete HDMI frame")
        if not frame.startswith(b"\xff\xd8") or not frame.endswith(b"\xff\xd9"):
            raise ValueError("Invalid JPEG frame")
        yield frame


class HdmiPreview:
    def __init__(self, buffer, port, version="", ip_provider=None, machine_model="Raspberry Pi", hardware_info=None):
        self._placeholder = lambda message: placeholder(message, version, ip_provider() if ip_provider else None, machine_model, hardware_info)
        self.buffer = buffer
        self.buffer.monoscope_buffer = type(buffer)()
        self.buffer.monoscope_buffer.set_placeholder(
            self._placeholder("Monoscope"), lambda: self._placeholder("Monoscope"))
        self.port = port
        self.thread = None
        self.cancel = threading.Event()
        self.disabled_frame = self._placeholder("HDMI source disabled (--ustreamer-port 0)")
        self.offline_frame = self._placeholder("HDMI source unavailable - reconnecting")
        self.waiting_frame = self._placeholder("Waiting for USB preview")

    def start(self):
        with self.buffer.condition:
            self.buffer.hdmi_enabled = bool(self.port)
            self.buffer.condition.notify_all()
        if self.thread is not None and self.thread.is_alive():
            return
        message = "HDMI source unavailable - reconnecting" if self.port else "HDMI source disabled (--ustreamer-port 0)"
        self.buffer.set_placeholder(self._placeholder(message), lambda: self._placeholder(message))
        if not self.port or self.buffer.stop_flag:
            return
        self.cancel.clear()
        self.thread = threading.Thread(target=self._run, name="hdmi-preview", daemon=True)
        self.thread.start()

    def stop(self):
        self.cancel.set()
        with self.buffer.condition:
            self.buffer.hdmi_enabled = False
            self.buffer.condition.notify_all()
        if self.thread is not None:
            self.thread.join()
            self.thread = None

    def select_usb(self):
        self.stop()
        self.buffer.set_placeholder(self.waiting_frame, lambda: self._placeholder("Waiting for USB preview"))

    def _run(self):
        url = "http://127.0.0.1:%d/stream" % self.port
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        failed = False
        while not self.cancel.is_set() and not self.buffer.stop_flag:
            with self.buffer.condition:
                self.buffer.condition.wait_for(lambda: self.buffer.live_consumers > 0 or
                    self.cancel.is_set() or self.buffer.stop_flag, timeout=0.5)
                if self.cancel.is_set() or self.buffer.stop_flag:
                    return
                if not self.buffer.live_consumers:
                    continue
            try:
                with opener.open(url, timeout=2) as response:
                    if "multipart/x-mixed-replace" not in response.headers.get("Content-Type", "").lower():
                        raise ValueError("HDMI source is not an MJPEG stream")
                    for frame in jpeg_frames(response):
                        if self.cancel.is_set() or self.buffer.stop_flag:
                            return
                        with self.buffer.condition:
                            if not self.buffer.live_consumers:
                                break
                        self.buffer.write(memoryview(frame))
                        if failed:
                            logging.info("HDMI preview connection restored")
                            failed = False
            except Exception as error:
                if self.cancel.is_set() or self.buffer.stop_flag:
                    return
                if not self.buffer.live_consumers:
                    continue
                self.buffer.set_placeholder(self.offline_frame, lambda: self._placeholder("HDMI source unavailable - reconnecting"))
                if not failed:
                    logging.warning("HDMI preview unavailable: %s", error)
                    failed = True
            if self.buffer.live_consumers:
                self.cancel.wait(1)
