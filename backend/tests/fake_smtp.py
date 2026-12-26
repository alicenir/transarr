"""A mail server on this computer that keeps what it is given. Username "me@home.test", password "abcd efgh ijkl"."""
from __future__ import annotations

import base64
import socketserver
import ssl
import threading
from email import message_from_bytes, policy
from email.message import EmailMessage

USER, PASSWORD = "me@home.test", "abcd efgh ijkl"


class _Talk(socketserver.StreamRequestHandler):
    def say(self, line: str) -> None:
        self.wfile.write(line.encode() + b"\r\n")

    def handle(self) -> None:
        self.say("220 here")
        while line := self.rfile.readline():
            word = line.split()[0].upper() if line.split() else b""
            if word == b"EHLO":
                self.say("250-here")
                self.say("250 AUTH PLAIN")
            elif word == b"AUTH":
                _, user, password = base64.b64decode(line.split()[2]).decode().split("\0")
                self.say("235 ok" if (user, password) == (USER, PASSWORD) else "535 no")
            elif word == b"RCPT":
                self.say("550 nobody" if b"nobody@" in line else "250 ok")
            elif word == b"DATA":
                self.say("354 go on")
                data = b""
                while (part := self.rfile.readline()) != b".\r\n":
                    data += part
                self.server.got.append(message_from_bytes(data, policy=policy.default))  # type: ignore[attr-defined]
                self.say("250 ok")
            elif word == b"QUIT":
                self.say("221 bye")
                return
            else:
                self.say("250 ok")


class FakeSmtp(socketserver.ThreadingTCPServer):
    daemon_threads = True

    def __init__(self, port: int = 0, tls: ssl.SSLContext | None = None):
        super().__init__(("127.0.0.1", port), _Talk)
        self.got: list[EmailMessage] = []
        if tls:
            self.socket = tls.wrap_socket(self.socket, server_side=True)
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def port(self) -> int:
        return self.server_address[1]

    def handle_error(self, request, client_address) -> None:  # noqa: ANN001 - a refused handshake is what a test is after
        pass

    def settings(self) -> dict:
        return {"mail_host": "127.0.0.1", "mail_port": self.port, "mail_security": "none", "mail_username": USER, "mail_password": PASSWORD}
