"""Gemeinsame OCR-Engine (RapidOCR) für alle Module, threadsicher."""

import threading

_engine = None
_lock = threading.Lock()


def run(img, native=False):
    """img: numpy RGB/BGR uint8 -> Liste [(box, text, conf), ...]
    native=True: Bild für die Texterkennung NICHT hochskalieren (Standard skaliert die kurze
    Seite auf mind. 736 px). Für kleine Ausschnitte mit normal großer Schrift ~4x schneller."""
    global _engine
    with _lock:
        if _engine is None:
            from rapidocr_onnxruntime import RapidOCR
            _engine = RapidOCR()
        det = getattr(_engine, "text_det", None)
        old = (det.limit_type, det.limit_side_len) if native and det is not None else None
        try:
            if old:
                det.limit_type, det.limit_side_len = "max", 2000
            res, _ = _engine(img)
        finally:
            if old:
                det.limit_type, det.limit_side_len = old
    return res or []


def preload(log=print):
    def work():
        try:
            run_dummy()
        except Exception as e:
            log(f"[ocr] nicht verfügbar: {e}")
    threading.Thread(target=work, daemon=True).start()


def run_dummy():
    import numpy as np
    run(np.zeros((32, 32, 3), dtype=np.uint8))
