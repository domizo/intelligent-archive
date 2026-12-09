"""Exercise the normal CLI trust policy and a test-scoped CA on the same HTTPS origin."""
import argparse
import json
import os
from pathlib import Path
import ssl
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer


ROOT = Path(__file__).resolve().parents[2]
OBJECT = b"local TLS range fixture"
ETAG = '"tls-fixture"'


def make_certificates(directory):
    def openssl(*args):
        subprocess.run(["openssl", *args], cwd=directory, check=True, capture_output=True)

    openssl("req", "-new", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
            "-keyout", "ca.key", "-out", "ca.pem", "-subj", "/CN=AIARC ephemeral test CA",
            "-addext", "basicConstraints=critical,CA:TRUE",
            "-addext", "keyUsage=critical,keyCertSign,cRLSign")
    openssl("req", "-new", "-newkey", "rsa:2048", "-nodes", "-keyout", "server.key",
            "-out", "server.csr", "-subj", "/CN=AIARC range fixture")
    (directory / "leaf.conf").write_text(
        "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\n"
        "extendedKeyUsage=serverAuth\nsubjectAltName=IP:127.0.0.1\n",
        encoding="ascii",
    )
    openssl("x509", "-req", "-in", "server.csr", "-CA", "ca.pem", "-CAkey", "ca.key",
            "-set_serial", "1", "-days", "1", "-sha256", "-extfile", "leaf.conf", "-out", "server.pem")


class RangeHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        selected = self.headers.get("Range")
        validator = self.headers.get("If-Match")
        self.server.ranges.append((selected, validator))
        if (selected, validator) == ("bytes=0-0", None):
            first, last = 0, 0
        elif (selected, validator) == ("bytes=6-8", ETAG):
            first, last = 6, 8
        else:
            self.send_error(400)
            return
        self.send_response(206)
        self.send_header("ETag", ETAG)
        self.send_header("Content-Range", f"bytes {first}-{last}/{len(OBJECT)}")
        self.send_header("Content-Length", str(last - first + 1))
        self.end_headers()
        self.wfile.write(OBJECT[first:last + 1])

    def log_message(self, *args):
        pass


def run(cli):
    with tempfile.TemporaryDirectory(prefix="aiarc-local-tls-") as temp:
        directory = Path(temp)
        make_certificates(directory)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(directory / "server.pem", directory / "server.key")
        with HTTPServer(("127.0.0.1", 0), RangeHandler) as origin:
            origin.ranges = []
            origin.socket = context.wrap_socket(origin.socket, server_side=True)
            url = f"https://127.0.0.1:{origin.server_port}/fixture.aiarc"
            thread = threading.Thread(target=origin.serve_forever, daemon=True)
            thread.start()
            try:
                result = subprocess.run([cli, "remote", "--allow-loopback", "inspect", url, "--json"],
                                        capture_output=True, timeout=30)
                if (result.returncode == 0 or origin.ranges
                        or b"cannot complete remote request" not in result.stderr):
                    raise RuntimeError("the normal CLI did not reject the untrusted fixture at TLS")
                env = dict(os.environ, IA_TEST_CA=str(directory / "ca.pem"), IA_TEST_ORIGIN=url)
                subprocess.run(["cargo", "test", "--locked", "--offline", "-p", "aiarc-http", "--lib",
                                "transport::tests::local_tls_range", "--", "--ignored", "--exact"],
                               cwd=ROOT, env=env, check=True, stdout=subprocess.DEVNULL, timeout=300)
            finally:
                origin.shutdown()
                thread.join()
            if origin.ranges != [("bytes=0-0", None), ("bytes=6-8", ETAG)]:
                raise RuntimeError("expected an initial range and a conditional range over HTTPS")
            return {"default_cli_rejected_untrusted_certificate": True, "untrusted_http_requests": 0,
                    "test_ca_validated": True, "https_ranges": origin.ranges, "response_bytes": 4,
                    "tls_library_of_test_origin": ssl.OPENSSL_VERSION}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli", type=Path, help="remote-enabled aiarc binary")
    parser.add_argument("--output", type=Path)
    arguments = parser.parse_args()
    report = json.dumps(run(arguments.cli.resolve()), indent=2) + "\n"
    if arguments.output:
        with arguments.output.open("x", encoding="utf-8") as out:
            out.write(report)
    print(report, end="")
