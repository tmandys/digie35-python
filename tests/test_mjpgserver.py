"""Run: python -m unittest discover -s tests -p test_mjpgserver.py"""
import importlib.util
import io
import tempfile
import threading
import unittest
from unittest.mock import patch
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "mjpg_under_test", Path(__file__).resolve().parents[1] / "digie35/mjpgserver.py")
mjpg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mjpg)


def handler(path, buffer=None):
    result = object.__new__(mjpg.StreamingHandler)
    result.path = path
    result.frames_buffer = buffer or mjpg.FrameBuffer()
    result.snapshot_list = mjpg.RingBuffer()
    result.wfile = io.BytesIO()
    result.client_address = ("test", 0)
    result.responses = []
    result.send_response = lambda code: result.responses.append(code)
    result.send_error = lambda code, *args: result.responses.append(code)
    result.send_header = lambda *args: None
    result.end_headers = lambda: None
    return result


class MjpgTests(unittest.TestCase):
    def test_monoscope_does_not_replace_live_source(self):
        live = mjpg.FrameBuffer()
        live.write(memoryview(b"\xff\xd8live\xff\xd9"))
        mono = live.monoscope_buffer = mjpg.FrameBuffer()
        mono.set_placeholder(b"\xff\xd8clock\xff\xd9")
        client = handler("/monoscope", live)
        client._wait_stream_drain = mono.stop
        client._wait_stream_headroom = lambda duration: None
        client.do_GET()
        self.assertIn(b"clock", client.wfile.getvalue())
        self.assertNotIn(b"live", client.wfile.getvalue())
        self.assertEqual(live.get_latest_frame(), b"\xff\xd8live\xff\xd9")
        self.assertFalse(live.stop_flag)
        self.assertEqual(live.live_consumers, 0)
        live.stop()
        self.assertTrue(mono.stop_flag)


    def test_late_clients_receive_and_repeat_placeholder(self):
        buffer = mjpg.FrameBuffer()
        jpeg = b"\xff\xd8placeholder\xff\xd9"
        buffer.set_placeholder(jpeg)
        clients = [handler("/stream", buffer), handler("/stream", buffer)]
        threads = []
        counts = [0, 0]
        ready = [threading.Event(), threading.Event()]
        class Output:
            def __init__(self, index): self.index = index
            def write(self, data):
                if data == jpeg:
                    counts[self.index] += 1
                    if counts[self.index] >= 2: ready[self.index].set()
        try:
            for i, client in enumerate(clients):
                client.wfile = Output(i)
                thread = threading.Thread(target=client.do_GET, daemon=True)
                threads.append(thread)
                thread.start()
            self.assertTrue(all(event.wait(3) for event in ready))
            self.assertEqual(buffer.get_latest_frame_info(), (None, None))
        finally:
            buffer.stop()
            for thread in threads: thread.join(2)
        self.assertTrue(all(not thread.is_alive() for thread in threads))


    def test_static_frame_is_followed_by_multipart_boundary(self):
        buffer = mjpg.FrameBuffer()
        buffer.set_placeholder(b"\xff\xd8placeholder\xff\xd9")
        h = handler("/stream", buffer)
        h._wait_stream_drain = buffer.stop
        h._wait_stream_headroom = lambda duration: None
        h.do_GET()
        self.assertEqual(h.wfile.getvalue(),
                         b"--FRAME\r\n\xff\xd8placeholder\xff\xd9\r\n--FRAME\r\n")


    def test_backpressure_skips_old_frames_without_blocking_other_clients(self):
        buffer = mjpg.FrameBuffer()
        buffer.write(memoryview(b"\xff\xd8first"))
        draining = threading.Event()
        release = threading.Event()
        received = []
        h = handler("/stream", buffer)
        def pending():
            draining.set()
            return 100 if not release.is_set() else 0
        h._stream_pending_bytes = pending
        class Output:
            def write(self, data):
                if data.startswith(b"\xff\xd8"):
                    received.append(data)
                    if len(received) == 2:
                        buffer.stop()
        h.wfile = Output()
        thread = threading.Thread(target=h.do_GET, daemon=True)
        thread.start()
        try:
            self.assertTrue(draining.wait(1))
            buffer.write(memoryview(b"\xff\xd8obsolete"))
            buffer.write(memoryview(b"\xff\xd8latest"))
            snapshot = handler("/snapshot", buffer)
            snapshot.do_GET()
            self.assertEqual(snapshot.wfile.getvalue(), b"\xff\xd8latest")
            self.assertEqual(received, [b"\xff\xd8first"])
            release.set()
            thread.join(2)
            self.assertEqual(received, [b"\xff\xd8first", b"\xff\xd8latest"])
        finally:
            release.set()
            buffer.stop()
            thread.join(2)
        self.assertFalse(thread.is_alive())

    def test_stalled_queue_has_bounded_wait(self):
        h = handler("/stream")
        h._stream_pending_bytes = lambda: 100
        with patch.object(mjpg.time, "monotonic", side_effect=[0, 11]):
            with self.assertRaises(TimeoutError):
                h._wait_stream_drain()

    def test_aborted_snapshot_closes_connection_without_second_response(self):
        buffer = mjpg.FrameBuffer()
        buffer.write(memoryview(b"\xff\xd8image"))
        for error in (BrokenPipeError, ConnectionResetError):
            class AbortedOutput:
                def write(self, data):
                    raise error("Client disconnected")
            h = handler("/snapshot", buffer)
            h.wfile = AbortedOutput()
            h.do_GET()
            self.assertTrue(h.close_connection)
            self.assertEqual(h.responses, [200])
        healthy = handler("/snapshot", buffer)
        healthy.do_GET()
        self.assertEqual(healthy.wfile.getvalue(), b"\xff\xd8image")

    def test_archive_paths_and_bad_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "photos"
            folder = base / ".previews/p/f"
            folder.mkdir(parents=True)
            mjpg.set_base_dir(base)
            self.addCleanup(mjpg.set_base_dir, None)
            (Path(tmp) / "photos-secret.preview.jpg").write_bytes(b"outside")
            (base / "secret.preview.jpg").write_bytes(b"outside previews")
            (folder / "image.preview.jpg").write_bytes(b"image")
            (folder / "image.preview.json").write_text("{broken")
            for path in ["/preview/archive/../../photos-secret", "/preview/archive/.././secret"]:
                h = handler(path)
                h.do_GET()
                self.assertEqual(h.responses, [404])
                self.assertEqual(h.wfile.getvalue(), b"")
            h = handler("/preview/archive/p/f/image")
            h.do_GET()
            self.assertEqual(h.responses, [200])
            self.assertEqual(h.wfile.getvalue(), b"image")
            h = handler("/preview/archive/p/f/image?info=1")
            h.do_GET()
            self.assertEqual(h.responses, [500])

    def test_slow_client_does_not_block_producer_or_other_client(self):
        buffer = mjpg.FrameBuffer()
        buffer.write(memoryview(b"\xff\xd8first"))
        blocked = threading.Event()
        release = threading.Event()
        produced = threading.Event()
        received = threading.Event()
        class SlowOutput:
            def write(self, data):
                blocked.set()
                release.wait(5)
        class FastOutput:
            def write(self, data):
                if data == b"\xff\xd8second":
                    received.set()
        slow = handler("/stream", buffer)
        slow.wfile = SlowOutput()
        fast = handler("/stream", buffer)
        fast.wfile = FastOutput()
        threads = []
        def start(callback):
            thread = threading.Thread(target=callback, daemon=True)
            threads.append(thread)
            thread.start()
        try:
            start(slow.do_GET)
            self.assertTrue(blocked.wait(1))
            def produce():
                buffer.write(memoryview(b"\xff\xd8second"))
                produced.set()
            start(produce)
            self.assertTrue(produced.wait(1), "Producer blocked on client output")
            start(fast.do_GET)
            self.assertTrue(received.wait(1), "Second client did not receive frame")
        finally:
            release.set()
            buffer.stop()
            for thread in threads:
                thread.join(2)
        self.assertTrue(all(not thread.is_alive() for thread in threads))

    def test_stop_wakes_client_waiting_for_first_frame(self):
        buffer = mjpg.FrameBuffer()
        waiting = threading.Event()
        original_wait = buffer.condition.wait
        def wait(*args, **kwargs):
            waiting.set()
            return original_wait(*args, **kwargs)
        buffer.condition.wait = wait
        h = handler("/stream", buffer)
        thread = threading.Thread(target=h.do_GET, daemon=True)
        thread.start()
        try:
            self.assertTrue(waiting.wait(1))
        finally:
            buffer.stop()
            thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(h.wfile.getvalue(), b"")


if __name__ == "__main__":
    unittest.main()
