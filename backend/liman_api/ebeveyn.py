"""Çalıştırıcı betik kapanınca servisin de kapanması.

Görev Zamanlayıcı bir görevi durdurunca yalnızca görevin kendi sürecini (çalıştırıcı PowerShell betiği)
kapatır; betiğin başlattığı zincir (cmd -> liman-api.exe -> python) açık kalır. Yeniden başlatılan görev
ikinci bir servis açar: canlı sayımda her geçiş iki kez yazılır.

Çözüm: betik kendi süreç numarasını LIMAN_EBEVEYN_PID ile verir; servis bu süreci izler ve kapanınca
`on_exit` çağrılır. Değişken yoksa (elle çalıştırma) hiçbir şey yapılmaz.
"""

from __future__ import annotations

import os
import threading
from typing import Callable

ENV = "LIMAN_EBEVEYN_PID"


def watch_parent(on_exit: Callable[[], None], interval: float = 3.0) -> threading.Thread | None:
    """LIMAN_EBEVEYN_PID süreci kapanınca on_exit() bir kez çağrılır (arka plan iş parçacığı)."""
    import psutil

    raw = os.environ.get(ENV, "").strip()
    if not raw.isdigit():
        return None
    try:
        parent = psutil.Process(int(raw))   # is_running() oluşturulma zamanını da denetler (numara yeniden kullanılırsa)
    except psutil.NoSuchProcess:
        on_exit()
        return None
    stop = threading.Event()

    def run() -> None:
        while not stop.wait(interval):
            try:
                alive = parent.is_running() and parent.status() != psutil.STATUS_ZOMBIE
            except psutil.Error:
                alive = False
            if not alive:
                on_exit()
                return

    t = threading.Thread(target=run, name="ebeveyn-izle", daemon=True)
    t.start()
    return t
