import http.server
import json
import os
import tempfile
import threading
import unittest

from reminders_sync.alerts import Alerts
from reminders_sync.store import Store


class AlertsTest(unittest.TestCase):
    def setUp(self):
        self.got = []
        got = self.got

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                got.append((self.headers["X-Notice-Token"], body["text"]))
                self.send_response(200)
                self.end_headers()

            def log_message(self, *args):
                pass

        self.srv = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.dir.name, "s.db"))

    def tearDown(self):
        self.srv.shutdown()
        self.store.db.close()
        self.dir.cleanup()

    def test_one_message_when_down_and_one_when_back(self):
        a = Alerts(f"http://127.0.0.1:{self.srv.server_port}/notice", "tok", self.store)
        a.up("keep")  # wasn't down: nothing
        a.down("keep", "Google refused the Keep sign-in.")
        a.down("keep", "again")
        a.up("keep")
        a.up("keep")
        self.assertEqual(self.got, [
            ("tok", "Grocery sync: Google Keep stopped syncing: Google refused the Keep sign-in."),
            ("tok", "Grocery sync: Google Keep is syncing again."),
        ])

    def test_down_survives_a_restart_and_a_dead_notice_url_is_harmless(self):
        Alerts("http://127.0.0.1:9/notice", "tok", self.store).down("alexa", "signed out")
        a = Alerts(f"http://127.0.0.1:{self.srv.server_port}/notice", "tok", self.store)
        a.down("alexa", "signed out")
        a.up("alexa")
        self.assertEqual([t for _, t in self.got], ["Grocery sync: Alexa is syncing again."])


if __name__ == "__main__":
    unittest.main()
