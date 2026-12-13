"""Watchdog du hub CAO : garde uvicorn vivant sur 127.0.0.1:8765.

Lance a l'ouverture de session via le raccourci ProjetCAO_Hub.lnk
(Installer_Hub_Auto.bat). Relance uvicorn s'il s'arrete.
"""
import socket
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
LOG = BASE / "logs" / "hub_service.log"
HOST, PORT = "127.0.0.1", 8765


def _log(message):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with LOG.open("a", encoding="utf-8") as f:
        f.write(f"[{stamp}] {message}\n")


def _port_open():
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex((HOST, PORT)) == 0


def main():
    if _port_open():
        _log("Hub deja actif sur le port 8765, watchdog arrete")
        return
    backoff = 3
    while True:
        _log("Demarrage uvicorn")
        proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app:app",
             "--host", HOST, "--port", str(PORT)],
            cwd=str(BASE),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        started = time.time()
        code = proc.wait()
        life = time.time() - started
        _log(f"uvicorn arrete (code {code}, apres {life:.0f}s)")
        if life > 60:
            backoff = 3
        time.sleep(backoff)
        backoff = min(backoff * 2, 60)


if __name__ == "__main__":
    main()
