import io
import unittest
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from digie35.hdmi_preview import HdmiPreview, jpeg_frames, placeholder
from digie35.mjpgserver import FrameBuffer
from PIL import Image

class HdmiTests(unittest.TestCase):
    def test_multiple_frames_and_jpeg_boundary_like_bytes(self):
        first = b"\xff\xd8data--fake\r\n\xff\xd9"
        second = b"\xff\xd8second\xff\xd9"
        stream = io.BytesIO(b"".join(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(f)).encode() + b"\r\n\r\n" + f + b"\r\n" for f in (first, second)))
        frames = jpeg_frames(stream)
        self.assertEqual(next(frames), first)
        self.assertEqual(next(frames), second)
        with self.assertRaises(EOFError): next(frames)

    def test_rejects_truncated_and_oversized_frames(self):
        for data in (b"--f\r\nContent-Length: 9\r\n\r\nabc", b"--f\r\nContent-Length: 999999999\r\n\r\n"):
            with self.subTest(data=data), self.assertRaises((ValueError, EOFError)):
                next(jpeg_frames(io.BytesIO(data)))

    def test_disabled_source_and_usb_transition_clear_measurement(self):
        buffer = FrameBuffer()
        relay = HdmiPreview(buffer, 0)
        buffer.write(memoryview(placeholder('live')))
        self.assertIsNotNone(buffer.get_latest_frame())
        relay.start()
        self.assertIsNone(relay.thread)
        self.assertIsNone(buffer.get_latest_frame())
        self.assertEqual(Image.open(io.BytesIO(buffer.frame)).size, (640, 360))
        buffer.write(memoryview(placeholder('live again')))
        relay.select_usb()
        self.assertEqual(buffer.frame, relay.waiting_frame)
        self.assertEqual(buffer.get_latest_frame_info(), (None, None))
        relay.stop()

class DemandTests(unittest.TestCase):
    def test_idle_snapshot_stream_and_reconnect(self):
        active = set()
        jpeg = b"\xff\xd8test\xff\xd9"
        class Upstream(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_GET(self):
                active.add(self)
                try:
                    self.send_response(200)
                    self.send_header('Content-Type', 'multipart/x-mixed-replace; boundary=f')
                    self.end_headers()
                    while True:
                        self.wfile.write(b'--f\r\nContent-Length: ' + str(len(jpeg)).encode() + b'\r\n\r\n' + jpeg + b'\r\n')
                        self.wfile.flush()
                        time.sleep(0.02)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                finally:
                    active.discard(self)
        server = ThreadingHTTPServer(('127.0.0.1', 0), Upstream)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        buffer = FrameBuffer()
        relay = HdmiPreview(buffer, server.server_port)
        def wait(predicate):
            deadline = time.monotonic() + 3
            while not predicate() and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(predicate())
        try:
            relay.start()
            time.sleep(0.15)
            self.assertFalse(active)
            self.assertEqual(buffer.snapshot(timeout=2)[0], jpeg)
            self.assertEqual(buffer.live_consumers, 0)
            wait(lambda: not active)
            buffer.acquire_live()
            buffer.acquire_live()
            wait(lambda: len(active) == 1)
            buffer.release_live()
            time.sleep(0.1)
            self.assertEqual(len(active), 1)
            buffer.release_live()
            wait(lambda: not active)
            # Cached data must not satisfy a new HDMI snapshot.
            previous = buffer.latest_timestamp
            self.assertEqual(buffer.snapshot(timeout=2)[0], jpeg)
            self.assertGreater(buffer.latest_timestamp, previous)
            wait(lambda: not active)
            relay.select_usb()
            buffer.acquire_live()
            time.sleep(0.1)
            self.assertFalse(active)
            buffer.release_live()
        finally:
            relay.stop()
            server.shutdown()
            server.server_close()
            thread.join(2)

    def test_snapshot_timeout_releases_demand_and_rejects_stale_frame(self):
        buffer = FrameBuffer()
        buffer.write(memoryview(b"\xff\xd8old\xff\xd9"))
        buffer.hdmi_enabled = True
        self.assertEqual(buffer.snapshot(timeout=0.01), (None, None))
        self.assertEqual(buffer.live_consumers, 0)

if __name__ == '__main__': unittest.main()
