"""Offline OCR when Vision is unavailable. Accept only a PNG on stdin."""
import json
from functools import lru_cache
import sys

import cv2
import numpy as np
from rapidocr_onnxruntime import RapidOCR


@lru_cache(maxsize=1)
def engine():
    return RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1, use_cls=False)


def read(data):
    image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    height, width = image.shape[:2]
    result, _ = engine()(image)
    rows = []
    for points, text, confidence in result or []:
        xs, ys = zip(*points)
        rows.append([text, min(xs)/width, min(ys)/height,
                     (max(xs)-min(xs))/width, (max(ys)-min(ys))/height, float(confidence)])
    return rows


if __name__ == '__main__':
    print(json.dumps(read(sys.stdin.buffer.read())))
