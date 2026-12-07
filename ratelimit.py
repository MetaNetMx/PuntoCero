"""Límite de solicitudes en memoria, por clave y con ventana deslizante.

Protege contra abuso desde una cuenta o hacia un correo concreto. Vive en el proceso, así que
cada réplica lleva su propia cuenta: es suficiente para una sola instancia de la app y no
sustituye al captcha o a los límites que configure Supabase para el registro y el inicio de sesión.
"""

from __future__ import annotations

from collections import deque
from threading import Lock
from time import monotonic


class RateLimiter:
    def __init__(self, limit: int, window_seconds: float, *, max_keys: int = 10_000):
        if limit < 1 or window_seconds <= 0:
            raise ValueError("El límite y la ventana deben ser positivos.")
        self.limit = limit
        self.window = window_seconds
        self.max_keys = max_keys
        self._hits: dict[str, deque[float]] = {}
        self._lock = Lock()

    def allow(self, key: str) -> bool:
        """Registra un intento para la clave y devuelve False si ya superó el límite."""
        now = monotonic()
        with self._lock:
            hits = self._hits.get(key)
            if hits is None:
                if len(self._hits) >= self.max_keys:
                    self._evict(now)
                hits = self._hits[key] = deque()
            while hits and hits[0] <= now - self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(now)
            return True

    def _evict(self, now: float) -> None:
        expired = [key for key, hits in self._hits.items() if not hits or hits[-1] <= now - self.window]
        for key in expired:
            del self._hits[key]
        if len(self._hits) >= self.max_keys:
            # Bajo un ataque con muchas claves distintas, olvidar la más antigua es preferible a crecer sin tope.
            oldest = min(self._hits, key=lambda key: self._hits[key][-1])
            del self._hits[oldest]
