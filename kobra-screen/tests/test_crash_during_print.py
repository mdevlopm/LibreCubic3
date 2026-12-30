"""app.sh: a crashing screen app switches to stock mode (Klipper stops) only when no print is running."""

import http.server
import os
import subprocess
import tempfile
import threading
import time
import unittest

APP_SH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.sh")


class CrashDuringPrintTests(unittest.TestCase):
    def setUp(self):
        test = self
        self.state = "printing"

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                body = ('{"result": {"status": {"print_stats": {"state": "%s"}}}}' % test.state).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = lambda *p: os.path.join(tmp.name, *p)
        for d in ("rinkhals", "home/apps/kobra-screen", "home/apps/vanilla-klipper", "proc", "logs", "gk"):
            os.makedirs(path(d))
        self.klipper_stopped, self.runs = path("klipper_stopped"), path("runs")
        with open(path("rinkhals", "tools.sh"), "w") as f:
            f.write("APP_STATUS_STARTED=started\nAPP_STATUS_STOPPED=stopped\nreport_status() { :; }\nlog() { :; }\n"
                    "get_app_property() { echo ''; }\nstop_app() { : > %r; }\n" % self.klipper_stopped)
        with open(path("python"), "w") as f:
            f.write("#!/bin/sh\necho x >> %r\nexit 1\n" % self.runs)
        os.chmod(path("python"), 0o755)
        self.env = dict(
            os.environ, RINKHALS_ROOT=path("rinkhals"), RINKHALS_HOME=path("home"), RINKHALS_LOGS=path("logs"),
            KOBRA_PID_FILE=path("pid"), KOBRA_HEARTBEAT_FILE=path("hb"), KOBRA_STOP_MARKER=path("stop"),
            KOBRA_TRIAL_MARKER=path("trial"), KOBRA_SUPERVISOR_PID_FILE=path("sup"), KOBRA_PROC_ROOT=path("proc"),
            KOBRA_SYS_NET=path("net"), KOBRA_STOCK_GK_DIR=path("gk"), KOBRA_PYTHON_BIN=path("python"),
            KOBRA_MAX_CRASHES="2", KOBRA_CRASH_WINDOW_SEC="30", KOBRA_PRINT_RETRY_SEC="0",
            MOONRAKER_PORT=str(self.server.server_port))
        self.addCleanup(lambda: open(path("stop"), "w").close() or time.sleep(1.2))

    def start(self):
        subprocess.run(["sh", APP_SH, "start"], env=self.env, capture_output=True, check=True)

    def wait(self, cond, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end and not cond():
            time.sleep(0.05)
        return cond()

    def launches(self):
        if not os.path.exists(self.runs):
            return 0
        with open(self.runs) as f:
            return len(f.readlines())

    def test_klipper_keeps_running_while_a_print_is_active(self):
        self.start()
        self.assertTrue(self.wait(lambda: self.launches() >= 4, 15), "the screen app must be started again and again")
        self.assertFalse(os.path.exists(self.klipper_stopped))
        self.state = "complete"
        self.assertTrue(self.wait(lambda: os.path.exists(self.klipper_stopped), 10), "stock mode after the print")

    def test_paused_print_counts_as_active(self):
        self.state = "paused"
        self.start()
        self.assertTrue(self.wait(lambda: self.launches() >= 3, 15))
        self.assertFalse(os.path.exists(self.klipper_stopped))

    def test_no_print_switches_to_stock_mode_as_before(self):
        self.state = "standby"
        self.start()
        self.assertTrue(self.wait(lambda: os.path.exists(self.klipper_stopped), 10))
        self.assertEqual(self.launches(), 2)


if __name__ == "__main__":
    unittest.main()
