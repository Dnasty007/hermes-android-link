import json
import unittest
from pathlib import Path

import link


SEND = """
<node clickable="true" resource-id="Compose:Draft:Send" content-desc="Send" bounds="[900,1800][1020,1920]" />
<node clickable="true" resource-id="com.example:id/banner" content-desc="Send message" bounds="[0,0][900,400]" />
<node clickable="false" resource-id="Compose:Draft:Send" bounds="[10,10][80,80]" />
<node clickable="true" content-desc="Send message" resource-id="" bounds="[10,10][80,80]" />
"""

DRAFT = """
<node resource-id="com.google.android.apps.messaging:id/compose_message_text" text="hello there friend this is long" />
<node resource-id="com.google.android.apps.messaging:id/message_text" text="(555) 555-0100" />
<node resource-id="com.google.android.apps.messaging:id/conversation_title" text="(555) 555-0100" />
"""


class LinkTests(unittest.TestCase):
    def test_resolve_contact_matches_name_or_last_ten_digits(self):
        contacts = [{"name": "Alex Smith", "number": "15555550100"}]
        self.assertEqual(link.resolve_contact(contacts, "alex smith")["name"], "Alex Smith")
        self.assertEqual(link.resolve_contact(contacts, "5555550100")["number"], "15555550100")
        self.assertIsNone(link.resolve_contact(contacts, "Sam"))
        self.assertIsNone(link.resolve_contact(contacts, ""))
        self.assertIsNone(link.resolve_contact([], "Alex Smith"))

    def test_send_point_uses_the_send_control_only(self):
        self.assertEqual(link.send_point(SEND), (960, 1860))
        wide = '<node clickable="true" resource-id="Compose:Draft:Send" bounds="[0,0][800,120]" />'
        self.assertIsNone(link.send_point(wide))

    def test_draft_match_and_clear(self):
        self.assertTrue(link.draft_matches(DRAFT, "hello there friend this is long"))
        self.assertFalse(link.draft_matches(DRAFT, "a different message entirely"))
        placeholder = '<node resource-id="compose_message_text" text="Text message" />'
        self.assertFalse(link.draft_matches(placeholder, "Text message"))
        empty = '<node resource-id="compose_message_text" text="" />'
        self.assertTrue(link.draft_cleared(empty, "hello"))
        self.assertFalse(link.draft_cleared(DRAFT, "hello there friend this is long"))

    def test_recipient_ignores_message_bubbles(self):
        self.assertTrue(link.recipient_visible(DRAFT, "15555550100"))
        bubble = '<node resource-id="message_text" text="(555) 555-0100" />'
        self.assertFalse(link.recipient_visible(bubble, "15555550100"))
        named = '<node resource-id="conversation_title" text="Alex Smith" />'
        self.assertTrue(link.recipient_visible(named, "15555550100", "Alex Smith"))
        self.assertFalse(link.recipient_visible(named, "15555550100"))

    def test_sms_uri_encodes_the_body(self):
        uri = link.sms_uri(link.EXAMPLE_NUMBER, "hi there & now")
        self.assertTrue(uri.startswith("sms:+15555550100?body="))
        self.assertNotIn(" ", uri)
        self.assertEqual(uri.split("body=", 1)[1], "hi%20there%20%26%20now")

    def test_setup_stops_until_the_user_is_needed(self):
        missing = "\n".join(link.setup_lines({"adb": "", "device": "none", "contacts": 0}))
        self.assertIn("NEED_USER adb", missing)
        self.assertIn("STOP", missing)
        locked = "\n".join(link.setup_lines({"adb": "adb", "device": "unauthorized", "contacts": 0}))
        self.assertIn("NEED_USER usb_allow", locked)
        unplugged = "\n".join(link.setup_lines({"adb": "adb", "device": "none", "contacts": 0}))
        self.assertIn("NEED_USER usb", unplugged)
        no_wifi = "\n".join(link.setup_lines({"adb": "adb", "device": "device", "phone_wifi": "", "contacts": 1}))
        self.assertIn("NEED_USER phone_wifi", no_wifi)
        no_contact = "\n".join(link.setup_lines({"adb": "adb", "device": "device", "phone_wifi": "192.0.2.20:5555", "contacts": 0}))
        self.assertIn("NEED_USER contact", no_contact)
        self.assertNotIn("192.0.2.20", no_contact)

    def test_ready_does_not_print_the_wifi_address(self):
        lines = link.setup_lines(
            {"adb": "adb", "device": "device", "phone_wifi": "198.51.100.20:5555", "contacts": 1, "ssh_host": False}
        )
        text = "\n".join(lines)
        self.assertIn("READY", text)
        self.assertIn("STATUS phone_wifi ok", text)
        self.assertNotIn("198.51.100.20", text)
        self.assertNotIn("install-remote", text)

    def test_ready_with_ssh_adds_the_hermes_steps(self):
        text = "\n".join(
            link.setup_lines(
                {"adb": "adb", "device": "device", "phone_wifi": "set", "contacts": 2, "ssh_host": True}
            )
        )
        self.assertIn("NEXT py -3 link.py install-remote", text)
        self.assertIn("NEXT py -3 link.py tunnel", text)
        self.assertNotIn("@", text)

    def test_listen_stays_on_loopback(self):
        self.assertEqual(link.parse_listen("127.0.0.1:8767"), ("127.0.0.1", 8767))
        with self.assertRaises(SystemExit):
            link.parse_listen("0.0.0.0:8767")

    def test_health_has_no_address(self):
        self.assertEqual(link.health_body(), {"ok": True, "phone": "android"})

    def test_tunnel_binds_loopback_on_both_ends(self):
        argv = link.tunnel_argv("user@203.0.113.10", 8767)
        self.assertIn("127.0.0.1:8767:127.0.0.1:8767", argv)
        self.assertNotIn("0.0.0.0:8767", " ".join(argv))

    def test_remote_install_copies_files_without_their_contents(self):
        secret = "not-a-real-token-value"
        commands = link.remote_install_argv("user@203.0.113.10", Path("hermes_phone.py"), Path("token"))
        flat = json.dumps(commands)
        self.assertNotIn(secret, flat)
        self.assertIn("scp", flat)
        self.assertIn("chmod 600", flat)

    def test_parse_contact_rejects_a_short_number(self):
        saved = link.parse_contact(f"Alex={link.EXAMPLE_NUMBER}")
        self.assertEqual(saved["number"], link.EXAMPLE_NUMBER)
        with self.assertRaises(SystemExit):
            link.parse_contact("Alex=555")

    def test_public_files_leave_personal_markers_out(self):
        banned = [
            "phone-" + "harness",
            "s24-" + "token",
            "Bran" + "don",
            "Penn" + "l",
            "Ray" + "lo",
            "drop" + "let",
        ]
        root = Path(__file__).resolve().parent
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            if "__pycache__" in path.parts or path.parent.name == "state" or path.name == "config.json":
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            for word in banned:
                self.assertNotIn(word, text, f"{word} in {path.name}")

    def test_compare_digest_rejects_a_bad_token(self):
        handler = link.BridgeHandler.__new__(link.BridgeHandler)
        handler.token = "abc"
        handler.headers = {"X-Link-Token": "nope"}
        self.assertFalse(handler._authorized())
        handler.headers = {"X-Link-Token": "abc"}
        self.assertTrue(handler._authorized())


if __name__ == "__main__":
    unittest.main()
