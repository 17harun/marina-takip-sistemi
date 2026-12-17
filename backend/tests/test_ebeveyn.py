"""Çalıştırıcı betik kapanınca servisin kapanması (ebeveyn.py)."""

import subprocess
import sys
import threading


def test_watch_parent_fires_when_parent_exits(monkeypatch):
    from liman_api.ebeveyn import ENV, watch_parent

    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        monkeypatch.setenv(ENV, str(p.pid))
        fired = threading.Event()
        assert watch_parent(fired.set, interval=0.1) is not None
        assert not fired.wait(0.5)          # ebeveyn yaşıyor: bir şey olmaz
        p.kill()
        p.wait()
        assert fired.wait(5)                # ebeveyn kapandı: servis kapanır
    finally:
        if p.poll() is None:
            p.kill()


def test_watch_parent_without_env_does_nothing(monkeypatch):
    from liman_api.ebeveyn import ENV, watch_parent

    monkeypatch.delenv(ENV, raising=False)
    assert watch_parent(lambda: (_ for _ in ()).throw(AssertionError("çağrılmamalı"))) is None
