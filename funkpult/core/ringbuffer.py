"""Ringpuffer für Audio: genau ein Schreiber und ein Leser, ohne Sperren.

Der Speicher wird einmal angelegt; Lesen und Schreiben kopieren nur in vorhandene Arrays.
Die Zähler steigen monoton und werden von genau einem Thread geschrieben (unter dem GIL atomar).
"""

from __future__ import annotations

import numpy as np


class AudioRing:
    __slots__ = ("buf", "size", "channels", "w", "r")

    def __init__(self, frames: int, channels: int = 2):
        self.size = int(frames)
        self.channels = channels
        self.buf = np.zeros((self.size, channels), np.float32)
        self.w = 0  # nur vom Schreiber verändert
        self.r = 0  # nur vom Leser verändert

    def available(self) -> int:
        return self.w - self.r

    def space(self) -> int:
        return self.size - (self.w - self.r)

    def write(self, data: np.ndarray) -> int:
        n = min(len(data), self.space())
        if n <= 0:
            return 0
        start = self.w % self.size
        first = min(n, self.size - start)
        self.buf[start:start + first] = data[:first]
        if n > first:
            self.buf[:n - first] = data[first:n]
        self.w += n
        return n

    def read_into(self, out: np.ndarray, n: int, offset: int = 0) -> int:
        """Bis zu n Frames nach out[offset:] kopieren. Gibt die Anzahl zurück."""
        n = min(n, self.available())
        if n <= 0:
            return 0
        start = self.r % self.size
        first = min(n, self.size - start)
        out[offset:offset + first] = self.buf[start:start + first]
        if n > first:
            out[offset + first:offset + n] = self.buf[:n - first]
        self.r += n
        return n

    def skip(self, n: int) -> int:
        n = min(n, self.available())
        self.r += max(0, n)
        return n
