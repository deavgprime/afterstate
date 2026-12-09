"""Resident randomness fixture. The warm challenge is never restored from disk."""

import hashlib
import json
import os
import random
import ssl
import time
from pathlib import Path

root = Path("/work")
resident = random.Random()
resident.random()
ssl.RAND_bytes(32)
challenge = os.urandom(32)


def publish(name, value):
    temporary = root / (name + ".next")
    temporary.write_text(json.dumps(value))
    temporary.replace(root / name)


ready = {"challenge": hashlib.sha256(challenge).hexdigest(), "pid": os.getpid()}
publish("ready.json", ready)
while True:
    command = root / "command.json"
    if command.exists():
        cfg = json.loads(command.read_text())
        command.unlink()
        if cfg.get("seeded_control"):
            resident.seed(0)
        if cfg.get("reseed"):
            resident.seed(os.urandom(64))
        values = {
            name: [hashlib.sha256(fn(32)).hexdigest() for _ in range(32)]
            for name, fn in [
                ("python", resident.randbytes),
                ("openssl", ssl.RAND_bytes),
                ("kernel", os.urandom),
            ]
        }
        result = {
            "token": cfg["token"],
            "challenge": hashlib.sha256(challenge).hexdigest(),
            "pid": os.getpid(),
            "samples": values,
        }
        publish("response.json", result)
    time.sleep(0.02)
