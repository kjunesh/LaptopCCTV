"""AI-powered object detection for Lycandrone v3.

Supports YOLOv8/v10 models via ONNX Runtime for person, vehicle, animal detection.
"""

from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import cv2
import numpy as np

LOG = logging.getLogger("laptopcctv.ai_detection")

try:
    import onnxruntime as ort
    ONNX_AVAILABLE = True
except ImportError:
    ONNX_AVAILABLE = False
    ort = None


@dataclass
class Detection:
    class_id: int
    class_name: str
    confidence: float
    bbox: tuple[int, int, int, int]  # x, y, w, h
    center: tuple[int, int]  # cx, cy


COCO_CLASSES = [
    "person", "bicycle", "car", "motorcycle", "airplane", "bus", "train", "truck",
    "boat", "traffic light", "fire hydrant", "stop sign", "parking meter", "bench",
    "bird", "cat", "dog", "horse", "sheep", "cow", "elephant", "bear", "zebra",
    "giraffe", "backpack", "umbrella", "handbag", "tie", "suitcase", "frisbee",
    "skis", "snowboard", "sports ball", "kite", "baseball bat", "baseball glove",
    "skateboard", "surfboard", "tennis racket", "bottle", "wine glass", "cup",
    "fork", "knife", "spoon", "bowl", "banana", "apple", "sandwich", "orange",
    "broccoli", "carrot", "hot dog", "pizza", "donut", "cake", "chair", "couch",
    "potted plant", "bed", "dining table", "toilet", "tv", "laptop", "mouse",
    "remote", "keyboard", "cell phone", "microwave", "oven", "toaster", "sink",
    "refrigerator", "book", "clock", "vase", "scissors", "teddy bear", "hair drier",
    "toothbrush"
]

VEHICLE_CLASSES = {2, 3, 5, 7}  # car, motorcycle, bus, truck
ANIMAL_CLASSES = {14, 15, 16, 17, 18, 19, 20, 21, 22, 23}  # bird, cat, dog, etc.
PERSON_CLASS = 0


class YOLODetector:
    """YOLO object detector using ONNX Runtime."""

    def __init__(
        self,
        model_path: str,
        input_size: tuple[int, int] = (640, 640),
        conf_threshold: float = 0.4,
        iou_threshold: float = 0.45,
        classes: Optional[list[int]] = None,
    ) -> None:
        if not ONNX_AVAILABLE:
            raise RuntimeError("onnxruntime not available. Install with: pip install onnxruntime")

        self._model_path = model_path
        self._input_size = input_size
        self._conf_threshold = conf_threshold
        self._iou_threshold = iou_threshold
        self._classes = classes or list(range(len(COCO_CLASSES)))
        self._session: Optional[ort.InferenceSession] = None
        self._lock = threading.Lock()
        self._input_name: Optional[str] = None
        self._output_names: list[str] = []

        self._load_model()

    def _load_model(self) -> None:
        if not os.path.exists(self._model_path):
            raise FileNotFoundError(f"Model not found: {self._model_path}")

        providers = ["CPUExecutionProvider"]
        try:
            import onnxruntime as ort
            available = ort.get_available_providers()
            if "CUDAExecutionProvider" in available:
                providers.insert(0, "CUDAExecutionProvider")
            elif "DmlExecutionProvider" in available:
                providers.insert(0, "DmlExecutionProvider")
        except Exception:
            pass

        self._session = ort.InferenceSession(self._model_path, providers=providers)
        self._input_name = self._session.get_inputs()[0].name
        self._output_names = [o.name for o in self._session.get_outputs()]
        LOG.info("Loaded YOLO model: %s (providers: %s)", self._model_path, providers)

    def detect(self, frame: np.ndarray) -> list[Detection]:
        if self._session is None:
            return []

        with self._lock:
            input_tensor = self._preprocess(frame)
            outputs = self._session.run(self._output_names, {self._input_name: input_tensor})
            detections = self._postprocess(outputs[0], frame.shape[:2])

        return detections

    def detect_filtered(
        self,
        frame: np.ndarray,
        target_classes: Optional[list[str]] = None,
        min_confidence: Optional[float] = None,
    ) -> list[Detection]:
        detections = self.detect(frame)

        if target_classes:
            target_ids = {COCO_CLASSES.index(c) for c in target_classes if c in COCO_CLASSES}
            detections = [d for d in detections if d.class_id in target_ids]

        if min_confidence is not None:
            detections = [d for d in detections if d.confidence >= min_confidence]

        return detections

    def _preprocess(self, frame: np.ndarray) -> np.ndarray:
        h, w = frame.shape[:2]
        target_h, target_w = self._input_size

        scale = min(target_w / w, target_h / h)
        new_w, new_h = int(w * scale), int(h * scale)

        resized = cv2.resize(frame, (new_w, new_h), interpolation=cv2.INTER_LINEAR)

        input_tensor = np.zeros((1, 3, target_h, target_w), dtype=np.float32)
        input_tensor[0, :, :new_h, :new_w] = resized.transpose(2, 0, 1) / 255.0

        return input_tensor

    def _postprocess(self, output: np.ndarray, original_shape: tuple[int, int]) -> list[Detection]:
        h, w = original_shape
        target_h, target_w = self._input_size

        scale = min(target_w / w, target_h / h)
        pad_w = (target_w - w * scale) / 2
        pad_h = (target_h - h * scale) / 2

        predictions = output[0].T
        detections = []

        for pred in predictions:
            conf = pred[4]
            if conf < self._conf_threshold:
                continue

            class_scores = pred[5:]
            class_id = int(np.argmax(class_scores))
            class_conf = class_scores[class_id]

            if class_conf < self._conf_threshold:
                continue

            if class_id not in self._classes:
                continue

            cx, cy, bw, bh = pred[:4]
            x1 = (cx - bw / 2 - pad_w) / scale
            y1 = (cy - bh / 2 - pad_h) / scale
            x2 = (cx + bw / 2 - pad_w) / scale
            y2 = (cy + bh / 2 - pad_h) / scale

            x1 = max(0, min(w, int(x1)))
            y1 = max(0, min(h, int(y1)))
            x2 = max(0, min(w, int(x2)))
            y2 = max(0, min(h, int(y2)))

            if x2 <= x1 or y2 <= y1:
                continue

            detections.append(Detection(
                class_id=class_id,
                class_name=COCO_CLASSES[class_id] if class_id < len(COCO_CLASSES) else f"class_{class_id}",
                confidence=float(conf * class_conf),
                bbox=(x1, y1, x2 - x1, y2 - y1),
                center=(int((x1 + x2) / 2), int((y1 + y2) / 2)),
            ))

        detections = self._nms(detections)
        return detections

    def _nms(self, detections: list[Detection]) -> list[Detection]:
        if not detections:
            return []

        boxes = np.array([d.bbox for d in detections])
        scores = np.array([d.confidence for d in detections])

        x1 = boxes[:, 0]
        y1 = boxes[:, 1]
        x2 = boxes[:, 0] + boxes[:, 2]
        y2 = boxes[:, 1] + boxes[:, 3]

        areas = (x2 - x1) * (y2 - y1)
        order = scores.argsort()[::-1]

        keep = []
        while order.size > 0:
            i = order[0]
            keep.append(i)

            xx1 = np.maximum(x1[i], x1[order[1:]])
            yy1 = np.maximum(y1[i], y1[order[1:]])
            xx2 = np.minimum(x2[i], x2[order[1:]])
            yy2 = np.minimum(y2[i], y2[order[1:]])

            w = np.maximum(0, xx2 - xx1)
            h = np.maximum(0, yy2 - yy1)
            inter = w * h
            iou = inter / (areas[i] + areas[order[1:]] - inter)

            order = order[np.where(iou <= self._iou_threshold)[0] + 1]

        return [detections[i] for i in keep]


class AIDetectionManager:
    """Manages AI detection for multiple cameras."""

    def __init__(self, models_dir: str = "models") -> None:
        self._models_dir = Path(models_dir)
        self._detectors: dict[str, YOLODetector] = {}
        self._lock = threading.Lock()
        self._enabled = ONNX_AVAILABLE

    def load_model(self, name: str, model_file: str, **kwargs) -> bool:
        if not self._enabled:
            LOG.warning("AI detection disabled: onnxruntime not available")
            return False

        model_path = self._models_dir / model_file
        if not model_path.exists():
            LOG.error("Model file not found: %s", model_path)
            return False

        try:
            detector = YOLODetector(str(model_path), **kwargs)
            with self._lock:
                self._detectors[name] = detector
            LOG.info("Loaded AI model '%s' from %s", name, model_path)
            return True
        except Exception as exc:
            LOG.error("Failed to load AI model '%s': %s", name, exc)
            return False

    def unload_model(self, name: str) -> None:
        with self._lock:
            self._detectors.pop(name, None)

    def detect(
        self,
        frame: np.ndarray,
        model: str = "yolov8n",
        target_classes: Optional[list[str]] = None,
        min_confidence: Optional[float] = None,
    ) -> list[Detection]:
        with self._lock:
            detector = self._detectors.get(model)
        if detector is None:
            return []

        return detector.detect_filtered(frame, target_classes, min_confidence)

    def detect_person(self, frame: np.ndarray, model: str = "yolov8n", min_confidence: float = 0.5) -> list[Detection]:
        return self.detect(frame, model, target_classes=["person"], min_confidence=min_confidence)

    def detect_vehicle(self, frame: np.ndarray, model: str = "yolov8n", min_confidence: float = 0.4) -> list[Detection]:
        return self.detect(frame, model, target_classes=["car", "motorcycle", "bus", "truck"], min_confidence=min_confidence)

    def detect_animal(self, frame: np.ndarray, model: str = "yolov8n", min_confidence: float = 0.4) -> list[Detection]:
        return self.detect(frame, model, target_classes=["bird", "cat", "dog", "horse", "sheep", "cow"], min_confidence=min_confidence)

    def detect_all(self, frame: np.ndarray, model: str = "yolov8n", min_confidence: float = 0.4) -> dict[str, list[Detection]]:
        return {
            "person": self.detect_person(frame, model, min_confidence),
            "vehicle": self.detect_vehicle(frame, model, min_confidence),
            "animal": self.detect_animal(frame, model, min_confidence),
            "other": [d for d in self.detect(frame, model, min_confidence=min_confidence)
                     if d.class_name not in ["person"] + ["car", "motorcycle", "bus", "truck"] + ["bird", "cat", "dog", "horse", "sheep", "cow"]],
        }

    def get_available_models(self) -> list[str]:
        with self._lock:
            return list(self._detectors.keys())

    def is_available(self) -> bool:
        return self._enabled


def download_yolo_model(model_name: str = "yolov8n", output_dir: str = "models") -> bool:
    """Download YOLO model from Ultralytics GitHub releases."""
    import urllib.request
    import ssl

    Path(output_dir).mkdir(parents=True, exist_ok=True)
    output_path = Path(output_dir) / f"{model_name}.onnx"

    if output_path.exists():
        LOG.info("Model already exists: %s", output_path)
        return True

    url = f"https://github.com/ultralytics/assets/releases/download/v8.4.0/{model_name}.onnx"

    try:
        LOG.info("Downloading %s from %s", model_name, url)
        ssl._create_default_https_context = ssl._create_unverified_context
        urllib.request.urlretrieve(url, output_path)
        LOG.info("Downloaded %s to %s", model_name, output_path)
        return True
    except Exception as exc:
        LOG.error("Failed to download model: %s", exc)
        return False