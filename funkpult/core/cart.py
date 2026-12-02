"""Cart Wall (M14): Jingle-Tasten, sofort startbereit (vorgeladen), über das Programm gelegt.

- Jede Taste spielt ihre Datei als **Overlay**: die Musik läuft weiter und wird auf Wunsch abgesenkt.
- Modus „einmal“ oder „Schleife“. Nochmal drücken = ausblenden.
- Vorgeladen werden bis zu MAX_PRELOAD Tasten (je ein kleiner Puffer), die übrigen starten bei Bedarf –
  dank des schnellen Dekoderstarts ebenfalls ohne hörbare Verzögerung.

Läuft im Planer-Thread (über `Planner.call`).
"""

from __future__ import annotations

import logging
import os

log = logging.getLogger("funkpult.cart")

MAX_PRELOAD = 24
PRELOAD_BUFFER_S = 3.0


class CartPlayer:
    def __init__(self, planner):
        self.planner = planner
        self.repo = planner.repo
        self.engine = planner.engine
        self._rev = -1
        self.buttons: dict[str, dict] = {}
        self._ready: dict[str, object] = {}      # Taste -> vorgeladenes Deck
        self.playing: dict[str, object] = {}     # Taste -> laufendes Deck
        self._stopping: set[int] = set()

    # ------------------------------------------------------------ Vorladen
    def sync(self) -> None:
        if self.repo.rev["cart"] == self._rev:
            return
        self._rev = self.repo.rev["cart"]
        self.buttons = {b["id"]: b for p in self.repo.cart_pages() for b in p["buttons"]}
        for bid in list(self._ready):
            b = self.buttons.get(bid)
            d = self._ready[bid]
            if b is None or d.info.get("path") != b["path"]:
                d.source.close()
                del self._ready[bid]
        self._fill()

    def _fill(self) -> None:
        for bid, b in list(self.buttons.items())[:MAX_PRELOAD]:
            if bid not in self._ready and os.path.exists(b["path"]):
                d = self._make(b)
                if d is not None:
                    self._ready[bid] = d

    def _make(self, b: dict):
        info = {"key": f"cart:{b['id']}", "path": b["path"], "source": "cart", "kind": "cart",
                "title": b.get("label") or "", "artist": "", "button_id": b["id"], "display": b.get("label") or ""}
        return self.planner._deck_for_path(b["path"], info, buffer_s=PRELOAD_BUFFER_S)

    # ------------------------------------------------------------ Bedienung
    def press(self, bid: str) -> dict:
        self.sync()
        b = self.buttons.get(bid) or self.repo.cart_button(bid)
        if b is None:
            raise LookupError("Cart-Taste nicht gefunden")
        cur = self.playing.get(bid)
        if cur is not None:                      # läuft schon -> ausblenden
            self._stopping.add(cur.id)
            self.engine.overlay_stop(cur.id, 0.3)
            return {"ok": True, "playing": False}
        d = self._ready.pop(bid, None) or self._make(b)
        if d is None:
            raise FileNotFoundError(f"Datei fehlt: {b['path']}")
        duck_db = float(b.get("duck_db") or 0.0)
        self.engine.overlay(d, duck=10 ** (duck_db / 20.0) if duck_db < 0 else 1.0)
        self.playing[bid] = d
        if bid in self.buttons and len(self._ready) < MAX_PRELOAD:
            nd = self._make(b)                    # gleich wieder vorladen (für schnelles Wiederholen)
            if nd is not None:
                self._ready[bid] = nd
        return {"ok": True, "playing": True}

    def stop_all(self, fade: float = 0.3) -> dict:
        for d in self.playing.values():
            self._stopping.add(d.id)
        self.engine.overlay_stop(None, fade)
        return {"ok": True}

    def on_closed(self, deck) -> None:
        """Vom Planer bei 'overlay_closed' aufgerufen."""
        bid = deck.info.get("button_id")
        if not bid or self.playing.get(bid) is not deck:
            return
        del self.playing[bid]
        stopped = deck.id in self._stopping
        self._stopping.discard(deck.id)
        b = self.buttons.get(bid)
        if b is not None and b.get("mode") == "loop" and not stopped:
            try:
                self.press(bid)                   # Schleife: sofort wieder starten
            except (LookupError, FileNotFoundError) as e:
                log.warning("Cart-Schleife: %s", e)

    def status(self) -> dict:
        snap = {o[2]: o[1] for o in self.engine.snapshot.overlays}
        return {"playing": {bid: snap.get(d.id) for bid, d in self.playing.items()},
                "preloaded": len(self._ready)}

    def close(self) -> None:
        for d in self._ready.values():
            d.source.close()
        self._ready.clear()
