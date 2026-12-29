"""Offline OCR when Vision is unavailable. Accept only a PNG on stdin."""

import json
import sys
from threading import local

import cv2
import numpy as np
from rapidocr_onnxruntime import RapidOCR

_worker = local()


def engine():
    # RapidOCR pipelines carry mutable per-image state.
    if not hasattr(_worker, "ocr"):
        _worker.ocr = RapidOCR(
            intra_op_num_threads=2, inter_op_num_threads=1, use_cls=False
        )
    return _worker.ocr


def read(data):
    image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    height, width = image.shape[:2]
    result, _ = engine()(image)
    rows = []
    for points, text, confidence in result or []:
        xs, ys = zip(*points)
        rows.append(
            [
                text,
                min(xs) / width,
                min(ys) / height,
                (max(xs) - min(xs)) / width,
                (max(ys) - min(ys)) / height,
                float(confidence),
            ]
        )
    return rows


if __name__ == "__main__":
    print(json.dumps(read(sys.stdin.buffer.read())))
