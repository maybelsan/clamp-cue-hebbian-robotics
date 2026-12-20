"""Local service identity. Browser credentials are separate from the robot token."""
import base64
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
from urllib.parse import urlsplit

ROOT = Path.home() / ".clamp-control"
FILE = ROOT / "credentials.json"


def credentials():
    directory = ROOT.lstat()
    if not stat.S_ISDIR(directory.st_mode) or directory.st_uid != os.getuid() or directory.st_mode & 0o077:
        raise PermissionError("Control directory must be private and owned by this user")
    fd = os.open(FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd) as f:
        st = os.fstat(fd)
        if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077
                or st.st_size > 512 or st.st_nlink != 1):
            raise PermissionError("Unsafe control credentials")
        data = json.load(f)
    if (not isinstance(data, dict) or not re.fullmatch("[0-9a-f]{64}", data.get("robot", ""))
            or not re.fullmatch("[0-9a-f]{32}", data.get("operator", ""))):
        raise ValueError("Invalid control credentials")
    return data


def initialize():
    ROOT.mkdir(mode=0o700, exist_ok=True)
    st = ROOT.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise PermissionError("Unsafe control directory")
    with os.fdopen(os.open(FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as f:
        json.dump(dict(robot=secrets.token_hex(32), operator=secrets.token_hex(16)), f)


def headers():
    return {"Authorization": "Bearer " + credentials()["robot"]}


def operator_header():
    return "Basic " + base64.b64encode(("operator:" + credentials()["operator"]).encode()).decode()


def local_request(url, method="GET", body=None, timeout=5):
    dest = urlsplit(url)
    if (dest.scheme != "http" or dest.hostname != "127.0.0.1" or dest.username is not None
            or dest.port not in (8799, 8797, int(os.getenv("ROBOT_PORT", "8799"))) or dest.fragment):
        raise ValueError("Use the configured loopback robot service")
    conn = http.client.HTTPConnection("127.0.0.1", dest.port, timeout=timeout)
    try:
        path = dest.path + ("?" + dest.query if dest.query else "")
        conn.request(method, path, body=body, headers={**headers(), "Content-Type": "application/json"})
        reply = conn.getresponse()
        return reply.status, reply.read(), reply.getheader("Content-Type", "application/json")
    finally:
        conn.close()


def validate(head, port):
    """Reject ambiguous HTTP framing and all browser-origin requests before body read."""
    lines = head[:-4].decode("ascii").split("\r\n")
    method, path, version = lines[0].split(" ")
    if version != "HTTP/1.1" or method not in ("GET","POST") or not path.startswith("/"):
        raise ValueError()
    fields = {}
    for line in lines[1:]:
        name, sep, value = line.partition(":")
        name = name.lower()
        if not sep or not re.fullmatch("[a-z0-9-]+", name) or name in fields:
            raise ValueError()
        fields[name] = value.strip(" \t")
    if (fields.get("host") != f"127.0.0.1:{port}" or "origin" in fields or
            any(k.startswith("sec-fetch-") for k in fields)):
        raise PermissionError()
    if not secrets.compare_digest(fields.get("authorization",""), headers()["Authorization"]):
        raise PermissionError()
    length = fields.get("content-length", "0")
    if ("transfer-encoding" in fields or "expect" in fields or "upgrade" in fields
            or not re.fullmatch("[0-9]{1,5}",length) or int(length)>65536
            or (method == "GET" and int(length))):
        raise ValueError()
    return method, path, int(length), fields.get("connection","").lower()=="close"


if __name__ == "__main__":
    cmd = sys.argv[1:]
    if cmd == ["init"]:
        initialize()
        print("Private credentials created. Run operator in a private terminal to sign in.")
    elif cmd == ["operator"] and sys.stdout.isatty():
        print("Username: operator\nPassword:", credentials()["operator"])
    elif cmd == ["health"]:
        status, body, _ = local_request("http://127.0.0.1:" + os.getenv("ROBOT_PORT","8799") + "/health")
        print(status, body.decode())
        sys.exit(status != 200)
    else:
        sys.exit("Use init, operator (private terminal only), or health")
