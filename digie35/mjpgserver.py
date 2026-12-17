#!/usr/bin/env python3

import os
import io
import time
import datetime
import logging
import json
import socket
import array
try:
    import fcntl
    import termios
except ImportError:  # Non-POSIX development hosts use write-time pacing only.
    fcntl = termios = None
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from threading import Condition, Thread
from urllib.parse import unquote, urlparse, parse_qs
from pathlib import Path


"""
FrameBuffer is a synchronized buffer which gets each frame and notifies to all waiting clients.
It implements write() method to be used in preview
"""
class FrameBuffer(object):
    def __init__(self):
        self.frame = None
        self.latest_frame = None
        self.latest_timestamp = None
        self.placeholder_renderer = None
        self.placeholder_second = None
        self.buffer = io.BytesIO()
        self.condition = Condition()
        self.stop_flag = False
        self.monoscope_buffer = None
        self.live_consumers = 0
        self.hdmi_enabled = False

    def acquire_live(self):
        with self.condition:
            self.live_consumers += 1
            self.condition.notify_all()

    def release_live(self):
        with self.condition:
            self.live_consumers -= 1
            self.condition.notify_all()

    def snapshot(self, timeout=5):
        with self.condition:
            if not self.hdmi_enabled:
                return self.latest_frame, self.latest_timestamp
            after = datetime.datetime.now(datetime.timezone.utc)
            self.acquire_live()
            try:
                ready = self.condition.wait_for(lambda: self.stop_flag or not self.hdmi_enabled or
                    (self.latest_timestamp is not None and self.latest_timestamp >= after), timeout)
                if ready and not self.stop_flag and self.latest_timestamp is not None and self.latest_timestamp >= after:
                    return self.latest_frame, self.latest_timestamp
                return None, None
            finally:
                self.release_live()

    ## buff is momoryview object
    def write(self, buf):
        # logging.getLogger().debug("FrameBuffer.write(%s, %s ..)" % (buf.nbytes, buf[0:2].hex()))
        if buf.nbytes > 2 and buf[0:2] == b'\xff\xd8':   # JPG header
            # New frame
            with self.condition:
                # write to buffer
                self.buffer.seek(0)
                self.buffer.write(buf)
                # crop buffer to exact size
                self.buffer.truncate()
                # save the frame
                self.frame = self.buffer.getvalue()
                self.latest_frame = self.frame
                self.placeholder_renderer = None
                self.latest_timestamp = datetime.datetime.now(datetime.timezone.utc)
                # notify all other threads
                self.condition.notify_all()

    def set_placeholder(self, frame, renderer=None):
        # Visible in /stream, but never available for measurement or capture.
        with self.condition:
            self.frame = frame
            self.placeholder_renderer = renderer
            self.placeholder_second = None
            self.latest_frame = None
            self.latest_timestamp = None
            self.condition.notify_all()

    def refresh_placeholder(self):
        # One render per second shared by all clients; no work for live frames.
        with self.condition:
            second = int(time.time())
            if self.placeholder_renderer is not None and second != self.placeholder_second:
                self.frame = self.placeholder_renderer()
                self.placeholder_second = second
                self.condition.notify_all()

    def get_latest_frame(self, not_older = None):
        with self.condition:
            if self.latest_timestamp is None or (not not_older is None and self.latest_timestamp < not_older):
                return None
            else:
                return self.latest_frame

    def get_latest_frame_info(self):
        with self.condition:
            return self.latest_frame, self.latest_timestamp

    def stop(self):
        if self.monoscope_buffer is not None:
            self.monoscope_buffer.stop()
        self.stop_flag = True
        with self.condition:
            self.condition.notify_all()

class RingBuffer(object):

    def __init__(self, size = 10):
        self._data = [None] * size
        self._full = False
        self._index = 0
        self.condition = Condition()

    def get_count(self):
        with self.condition:
            return len(self._data) if self._full else self._index

    def add(self, id, val):
        # logging.getLogger().debug("RingBuffer.add(%s)" % (id))
        with self.condition:
            self._data[self._index] = (id, val)
            self._index = (self._index + 1) % len(self._data)
            self._full = self._full or self._index == 0

    def get(self, id):
        # logging.getLogger().debug("RingBuffer.get(%s)" % (id))
        with self.condition:
            if isinstance(id, int):
                idx = id
                if idx >= 0 and idx < len(self._data):
                    item = self._data[(self._index - idx - 1) % len(self._data)]
                    if item:
                        return item[1]
            else:
                cnt = len(self._data) if self._full else self._index
                idx = 0
                while idx < cnt:
                    item = self._data[(self._index - idx - 1) % len(self._data)]
                    #logging.getLogger().debug("RingBuffer.get(%s), %s, %s" % (id, idx, item[0]))
                    if item[0] == id:
                        #logging.getLogger().debug("RingBuffer.get(%s) found" % id)
                        return item[1]
                    idx += 1
            return None

    def update(self, id, val):
        # logging.getLogger().debug("RingBuffer.update(%s, %s)" % (id, val))
        with self.condition:
            if isinstance(id, int):
                idx = id
                if idx >= 0 and idx < len(self._data):
                    item = self._data[(self._index - idx - 1) % len(self._data)]
                    if item:
                        self._data[(self._index - idx - 1) % len(self._data)] = (item[0], val)
            else:
                cnt = len(self._data) if self._full else self._index
                idx = 0
                while idx < cnt:
                    item = self._data[(self._index - idx - 1) % len(self._data)]
                    if item[0] == id:
                        self._data[(self._index - idx - 1) % len(self._data)] = (id, val)
                        break
                    idx += 1

    def remove(self, id):
        with self.condition:
            count = len(self._data) if self._full else self._index
            items = [self._data[(self._index - count + i) % len(self._data)] for i in range(count)]
            items = [item for item in items if item[0] != id]
            self._data = items + [None] * (len(self._data) - len(items))
            self._full = len(items) == len(self._data)
            self._index = len(items) % len(self._data)

    def foreach(self, callback):
        with self.condition:
            cnt = len(self._data) if self._full else self._index
            idx = 0
            result = []
            while idx < cnt:
                item = self._data[(self._index - idx - 1) % len(self._data)]
                result.append(callback(item[0], item[1]))
                idx += 1
            return result

"""
StreamingHandler extent http.server.SimpleHTTPRequestHandler class to handle mjpg file for live stream
"""
class StreamingHandler(SimpleHTTPRequestHandler):
    timeout = 10  # Bound socket writes when a client stops receiving.

    def _configure_stream_socket(self):
        connection = getattr(self, "connection", None)
        if connection is not None:
            connection.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 32 * 1024)

    def _stream_pending_bytes(self):
        connection = getattr(self, "connection", None)
        if connection is None or fcntl is None or not hasattr(termios, "TIOCOUTQ"):
            return 0
        pending = array.array("i", [0])
        fcntl.ioctl(connection.fileno(), termios.TIOCOUTQ, pending, True)
        return pending[0]

    def _wait_stream_drain(self):
        deadline = time.monotonic() + self.timeout
        while not self.frames_buffer.stop_flag and self._stream_pending_bytes() > 0:
            if time.monotonic() >= deadline:
                raise TimeoutError("Preview client did not drain its send queue")
            time.sleep(0.01)

    def _wait_stream_headroom(self, duration):
        # Leave 20% of the measured frame delivery time free for control traffic.
        # Waiting releases the shared frame lock; no per-client frame backlog.
        deadline = time.monotonic() + duration * 0.25
        with self.frames_buffer.condition:
            while not self.frames_buffer.stop_flag:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self.frames_buffer.condition.wait(remaining)

    def __init__(self, frames_buffer, snapshot_list, *args):
        self.frames_buffer = frames_buffer
        self.snapshot_list = snapshot_list
        logging.getLogger().log(logging.DEBUG-1, "new StreamingHandler")
        super().__init__(*args)

    def __del__(self):
        logging.getLogger().log(logging.DEBUG-1, f"Remove StreamingHandler")

    def log_message(self, format, *args):
        if logging.getLogger().getEffectiveLevel() <= logging.DEBUG-1:
            super().log_message(format, *args)

    def do_GET(self):
        demand_buffer = self.frames_buffer if urlparse(self.path).path == '/stream' else None
        if demand_buffer is not None:
            demand_buffer.acquire_live()
        try:
            self._serve_get()
        except (BrokenPipeError, ConnectionResetError) as error:
            # A browser may abort a snapshot on timeout or when switching preview.
            # Do not attempt another HTTP response on the closed connection.
            self.close_connection = True
            logging.getLogger().debug("Preview client disconnected while serving %s: %s", self.path, error)
        finally:
            if demand_buffer is not None:
                demand_buffer.release_live()

    def _serve_get(self):
        # TODO: CORS headers also to send_error()
        parsed = urlparse(self.path)
        query_params = parse_qs(parsed.query)
        path = unquote(parsed.path[1:])
        logging.getLogger().log(logging.DEBUG-1, f"path: %s, query: %s" % (path, query_params))
        if path == 'monoscope':
            monoscope = self.frames_buffer.monoscope_buffer
            if monoscope is None:
                self.send_error(503, 'Monoscope is not ready')
                return
            self.frames_buffer = monoscope
        if path in ('stream', 'monoscope'):
            self._configure_stream_socket()
            self.send_response(200)
            self.send_header('Age', 0)
            self.send_header('Cache-Control', 'no-cache, no-store, private')
            self.send_header('Pragma', 'no-cache')
            self.send_header('Content-Type', 'multipart/x-mixed-replace; boundary=FRAME')
            self._send_cors_headers()
            self.end_headers()
            try:
                # tracking serving time
                start_time = time.time()
                frame_count = 0
                frame = None
                first_frame = True
                # endless stream
                while not self.frames_buffer.stop_flag:
                    with self.frames_buffer.condition:
                        # wait for a new frame
                        changed = self.frames_buffer.condition.wait_for(
                            lambda: self.frames_buffer.stop_flag or
                            self.frames_buffer.frame is not frame, timeout=1.0)
                        if self.frames_buffer.stop_flag:
                            break
                        # Browsers may wait for the following multipart frame
                        # before painting. Repeat only placeholders at 1 FPS.
                        if not changed and (frame is None or self.frames_buffer.latest_frame is not None):
                            continue
                        self.frames_buffer.refresh_placeholder()
                        # it's available, pick it up
                        frame = self.frames_buffer.frame
                    # Send immutable bytes outside the shared buffer lock.
                    delivery_started = time.monotonic()
                    if first_frame:
                        self.wfile.write(b'--FRAME\r\n')
                        first_frame = False
                    self.send_header('Content-Type', 'image/jpeg')
                    self.send_header('Content-Length', len(frame))
                    self.end_headers()
                    self.wfile.write(frame)
                    # Complete the multipart boundary immediately, including for a static placeholder.
                    self.wfile.write(b'\r\n--FRAME\r\n')
                    self._wait_stream_drain()
                    self._wait_stream_headroom(time.monotonic() - delivery_started)
                    # count frames
                    frame_count += 1
                    # calculate FPS every 5s
                    if (time.time() - start_time) > 5:
                        fps = frame_count / (time.time() - start_time)
                        logging.getLogger().log(logging.DEBUG-1, f"FPS: %s" % (fps))
                        frame_count = 0
                        start_time = time.time()
            except Exception as e:
                print(f'Removed streaming client {self.client_address}, {str(e)}')
        elif path == 'snapshot':
            frame, timestamp = self.frames_buffer.snapshot()
            if frame != None:
                self.send_response(200)
                self.send_header('Age', 0)
                self.send_header('Cache-Control', 'no-store, no-cache, must-revalidate, max-age=0, private')
                self.send_header('Pragma', 'no-cache')
                self.send_header('Expires', '0')
                self.send_header('Content-Type', 'image/jpeg')
                self.send_header('Content-Length', str(len(frame)))
                self.send_header('X-Timestamp', timestamp.isoformat())
                self._send_cors_headers()
                self.end_headers()
                self.wfile.write(frame)

            else:
                self.send_error(503, "No live image available")
        elif path == 'stats':
            stats = {
                # TODO: some metrics
            }
            self.send_response(200)
            self.send_header('Cache-Control', 'no-store, no-cache, must-revalidate, max-age=0')
            self.send_header('Pragma', 'no-cache')
            self.send_header('Expires', '0')
            self.send_header('Content-Type', 'application/json')
            self._send_cors_headers()
            self.end_headers()
            self.wfile.write(json.dumps(stats).encode("utf-8"))

        elif path.startswith("preview/"):
            parts = unquote(path).split("/")
            parts.pop(0)
            src = parts.pop(0) if parts else None
            # logging.getLogger().debug("src: %s, parts: %s" % (src, parts))
            info = query_params.get("info", 0)
            if src == "archive" and base_directory != None:
                if len(parts) < 3:
                    self.send_error(404, "File not found 1")
                else:
                    id = os.path.join(parts[0], parts[1], parts[2])
                    archive_dir = (base_directory / ".previews").resolve()
                    abs_path = (archive_dir / (id + ".preview." + ("json" if info else "jpg"))).resolve()
                    if not abs_path.is_relative_to(archive_dir):
                        self.send_error(404, "File not found")
                        return
                    cached = self.snapshot_list.get(id)
                    # logging.getLogger().debug("id: %s, abs_path: %s, parts: %s, incache: %s" % (id, abs_path, parts, cached != None))
                    payload = None
                    if cached != None:
                        if info:
                            payload = cached["json"]
                        else:
                            payload = cached["frame"]
                    elif os.path.isfile(abs_path):
                        if info:
                            with open(abs_path, "r", encoding="utf-8") as f:
                                try:
                                    payload = json.load(f)
                                except (json.JSONDecodeError, UnicodeDecodeError):
                                    self.send_error(500, "Parsing error")
                                    return
                        else:
                            with open(abs_path, "rb") as f:
                                payload = f.read()

                    if payload:
                        if info:
                            payload["from_cache"] = cached != None

                        self._send_response_200(info, payload)
                    else:
                        self.send_error(404, "File not found 2")
            elif src == "latest":
                if not parts or parts[0] == "":
                    def get_json(id, item):
                        return item["json"]

                    self._send_response_200(True, self.snapshot_list.foreach(get_json))
                    return

                elif parts[0].isdigit():
                    item = self.snapshot_list.get(int(parts[0]))
                    if item != None:
                        if info:
                            payload = item["json"] | {"from_cache": True}
                        else:
                            payload = item["frame"] if item["frame"] != None else ""
                        self._send_response_200(info, payload)
                        return
                self.send_error(404, "Preview not found")

        else:
            self.send_error(404, "Not found")
            # fallback to default handler
            # super().do_GET()

    def _send_response_200(self, json_type, payload):
        if json_type:
            payload = json.dumps(payload).encode("utf-8")

        self.send_response(200)
        self.send_header('Content-Type', 'application/json' if json_type else 'image/jpeg')
        self.send_header('Content-Length', str(len(payload)))
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(payload)

    def _send_cors_headers(self):
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Expose-Headers', 'X-Timestamp')
        self.send_header('Access-Control-Allow-Headers', '*')
        self.send_header('Access-Control-Allow-Method', 'GET, OPTIONS')

def set_base_dir(dir):
    global base_directory
    if dir != None:
        base_directory = Path(dir).resolve()
    else:
        base_directory = None
    logging.getLogger().log(logging.DEBUG, f"set_base_dir(%s): %s" % (dir, base_directory))


global base_directory
base_directory = None

def run_httpd(httpd):
    httpd.serve_forever()

def start_http_server(addr, port):
    frame_buffer = FrameBuffer()
    snapshot_list = RingBuffer()
    address = (addr, port)
    logging.getLogger().debug(f"HTTP server listening on %s:%s" % address)
    httpd = ThreadingHTTPServer(address, lambda *args: StreamingHandler(frame_buffer, snapshot_list, *args))
    httpd_thread = Thread(target=run_httpd, kwargs={
        "httpd": httpd,
        })
    httpd_thread.start()
    return (httpd_thread, frame_buffer, snapshot_list, httpd)

def stop_http_server():
    global stop_flag
    stop_flag = True
