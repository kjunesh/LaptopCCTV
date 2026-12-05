"""AI-powered object detection and segmentation for Lycandrone v3.

The default model family is YOLOv8/v10 (ONNX Runtime).  Additional adapters
cover EfficientDet detection models and Segment Anything (SAM) encoder/decoder
pairs.  Missing models or an absent ONNX Runtime never prevent the server from
starting; detection simply reports that it is unavailable.
"""

from __future__ import annotations

import base64
import logging
import os
import ssl
import threading
import time
import urllib.request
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

    def as_dict(self) -> dict:
        return {
            "class_id": self.class_id,
            "class_name": self.class_name,
            "confidence": round(float(self.confidence), 4),
            "bbox": list(self.bbox),
            "center": list(self.center),
        }


@dataclass
class Segmentation:
    mask: np.ndarray
    score: float
    bbox: tuple[int, int, int, int]
    width: int
    height: int
    area: int

    def as_dict(self, include_mask: bool = True) -> dict:
        data = {
            "score": round(float(self.score), 4),
            "bbox": list(self.bbox),
            "width": self.width,
            "height": self.height,
            "area": self.area,
        }
        if include_mask:
            ok, buffer = cv2.imencode(".png", self.mask)
            if ok:
                data["mask_png_base64"] = base64.b64encode(buffer.tobytes()).decode("ascii")
        return data


@dataclass
class DetectorStats:
    inference_count: int = 0
    error_count: int = 0
    total_latency_ms: float = 0.0
    last_latency_ms: float = 0.0
    last_error: str = ""
    last_error_at: Optional[float] = None
    last_used_at: Optional[float] = None

    def as_dict(self, architecture: str = "", task: str = "") -> dict:
        average = (
            self.total_latency_ms / self.inference_count
            if self.inference_count
            else 0.0
        )
        return {
            "architecture": architecture,
            "task": task,
            "inference_count": self.inference_count,
            "error_count": self.error_count,
            "last_latency_ms": round(self.last_latency_ms, 2),
            "average_latency_ms": round(average, 2),
            "last_error": self.last_error,
            "last_error_at": self.last_error_at,
            "last_used_at": self.last_used_at,
        }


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

SUPPORTED_ARCHITECTURES = [
    {
        "id": "yolo",
        "name": "YOLOv8 / YOLOv10",
        "task": "detection",
        "description": "Default real-time detector. Use an Ultralytics ONNX export.",
        "default_model": "yolov8n.onnx",
    },
    {
        "id": "efficientdet",
        "name": "EfficientDet / EfficientDet-Lite",
        "task": "detection",
        "description": "TensorFlow or ONNX EfficientDet exports with COCO labels.",
        "default_model": "efficientdet_lite0.onnx",
    },
    {
        "id": "sam",
        "name": "Segment Anything (SAM)",
        "task": "segmentation",
        "description": "Point or box prompted segmentation using encoder/decoder ONNX files.",
        "default_model": "sam_vit_b_encoder.onnx",
    },
]


def _providers() -> list[str]:
    providers = ["CPUExecutionProvider"]
    try:
        available = ort.get_available_providers() if ort is not None else []
        if "CUDAExecutionProvider" in available:
            providers.insert(0, "CUDAExecutionProvider")
        elif "DmlExecutionProvider" in available:
            providers.insert(0, "DmlExecutionProvider")
    except Exception:
        pass
    return providers


def _nms(detections: list[Detection], iou_threshold: float) -> list[Detection]:
    if not detections:
        return []

    boxes = np.array([d.bbox for d in detections], dtype=np.float32)
    scores = np.array([d.confidence for d in detections], dtype=np.float32)

    x1 = boxes[:, 0]
    y1 = boxes[:, 1]
    x2 = boxes[:, 0] + boxes[:, 2]
    y2 = boxes[:, 1] + boxes[:, 3]

    areas = np.maximum(0.0, (x2 - x1) * (y2 - y1))
    order = scores.argsort()[::-1]
    keep: list[int] = []

    while order.size > 0:
        index = int(order[0])
        keep.append(index)
        xx1 = np.maximum(x1[index], x1[order[1:]])
        yy1 = np.maximum(y1[index], y1[order[1:]])
        xx2 = np.minimum(x2[index], x2[order[1:]])
        yy2 = np.minimum(y2[index], y2[order[1:]])

        width = np.maximum(0.0, xx2 - xx1)
        height = np.maximum(0.0, yy2 - yy1)
        intersection = width * height
        union = areas[index] + areas[order[1:]] - intersection
        iou = intersection / np.maximum(1e-9, union)
        order = order[np.where(iou <= iou_threshold)[0] + 1]

    return [detections[i] for i in keep]


class OnnxDetectorBase:
    """Shared ONNX session, statistics and error handling."""

    architecture = "onnx"
    task = "detection"

    def __init__(self, model_path: str) -> None:
        if not ONNX_AVAILABLE:
            raise RuntimeError("onnxruntime not available. Install with: pip install onnxruntime")

        self._model_path = str(model_path)
        self._lock = threading.RLock()
        self._stats = DetectorStats()
        self._session: Optional[Any] = None
        self._input_name: str = ""
        self._output_names: list[str] = []

    def _load_session(self) -> None:
        if not os.path.exists(self._model_path):
            raise FileNotFoundError(f"Model not found: {self._model_path}")
        providers = _providers()
        self._session = ort.InferenceSession(self._model_path, providers=providers)
        self._input_name = self._session.get_inputs()[0].name
        self._output_names = [output.name for output in self._session.get_outputs()]
        LOG.info(
            "Loaded %s model: %s (providers: %s)",
            self.architecture,
            self._model_path,
            providers,
        )

    @property
    def stats(self) -> dict:
        with self._lock:
            return self._stats.as_dict(self.architecture, self.task)

    def _started(self) -> float:
        return time.perf_counter()

    def _record_success(self, started: float) -> None:
        elapsed = (time.perf_counter() - started) * 1000.0
        with self._lock:
            self._stats.inference_count += 1
            self._stats.last_latency_ms = elapsed
            self._stats.total_latency_ms += elapsed
            self._stats.last_used_at = time.time()
            self._stats.last_error = ""

    def _record_error(self, started: float, exc: BaseException) -> None:
        elapsed = (time.perf_counter() - started) * 1000.0
        with self._lock:
            self._stats.error_count += 1
            self._stats.last_latency_ms = elapsed
            self._stats.last_error = f"{type(exc).__name__}: {exc}"
            self._stats.last_error_at = time.time()


class YOLODetector(OnnxDetectorBase):
    """YOLO object detector using ONNX Runtime."""

    architecture = "yolo"
    task = "detection"

    def __init__(
        self,
        model_path: str,
        input_size: tuple[int, int] = (640, 640),
        conf_threshold: float = 0.4,
        iou_threshold: float = 0.45,
        classes: Optional[list[int]] = None,
        class_names: Optional[list[str]] = None,
    ) -> None:
        super().__init__(model_path)
        self._input_size = input_size
        self._conf_threshold = conf_threshold
        self._iou_threshold = iou_threshold
        self._class_names = list(class_names or COCO_CLASSES)
        self._classes = classes or list(range(len(self._class_names)))
        self._load_session()

    @property
    def class_names(self) -> list[str]:
        return list(self._class_names)

    def detect(self, frame: np.ndarray) -> list[Detection]:
        if self._session is None:
            return []
        if frame is None or not isinstance(frame, np.ndarray) or frame.size == 0 or frame.ndim != 3:
            return []

        started = self._started()
        try:
            with self._lock:
                input_tensor = self._preprocess(frame)
                outputs = self._session.run(
                    self._output_names, {self._input_name: input_tensor}
                )
                detections = self._postprocess(outputs[0], frame.shape[:2])
            self._record_success(started)
            return detections
        except Exception as exc:
            self._record_error(started, exc)
            raise

    def detect_filtered(
        self,
        frame: np.ndarray,
        target_classes: Optional[list[str]] = None,
        min_confidence: Optional[float] = None,
    ) -> list[Detection]:
        detections = self.detect(frame)

        if target_classes:
            target_ids = {
                self._class_names.index(name)
                for name in target_classes
                if name in self._class_names
            }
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
        rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB)

        input_tensor = np.zeros((1, 3, target_h, target_w), dtype=np.float32)
        input_tensor[0, :, :new_h, :new_w] = rgb.transpose(2, 0, 1) / 255.0

        return input_tensor

    def _postprocess(self, output: np.ndarray, original_shape: tuple[int, int]) -> list[Detection]:
        h, w = original_shape
        target_h, target_w = self._input_size

        scale = min(target_w / w, target_h / h)
        pad_w = (target_w - w * scale) / 2
        pad_h = (target_h - h * scale) / 2

        predictions = output[0].T
        detections: list[Detection] = []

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
                class_name=(
                    self._class_names[class_id]
                    if class_id < len(self._class_names)
                    else f"class_{class_id}"
                ),
                confidence=float(conf * class_conf),
                bbox=(x1, y1, x2 - x1, y2 - y1),
                center=(int((x1 + x2) / 2), int((y1 + y2) / 2)),
            ))

        return _nms(detections, self._iou_threshold)


class EfficientDetDetector(OnnxDetectorBase):
    """EfficientDet / EfficientDet-Lite detector using ONNX Runtime.

    Both TensorFlow Object Detection exports (boxes, classes, scores,
    num_detections) and single-output ``[x1, y1, x2, y2, score, class]``
    exports are understood.  The input layout is read from the ONNX graph so
    NCHW and NHWC models both work.
    """

    architecture = "efficientdet"
    task = "detection"

    def __init__(
        self,
        model_path: str,
        input_size: tuple[int, int] = (512, 512),
        conf_threshold: float = 0.4,
        iou_threshold: float = 0.45,
        classes: Optional[list[int]] = None,
        class_names: Optional[list[str]] = None,
        class_offset: Optional[int] = None,
        normalize: bool = True,
    ) -> None:
        super().__init__(model_path)
        self._input_size = input_size
        self._conf_threshold = conf_threshold
        self._iou_threshold = iou_threshold
        self._class_names = list(class_names or COCO_CLASSES)
        self._classes = classes
        self._class_offset = class_offset
        self._normalize = normalize
        self._layout = "nhwc"
        self._input_type = "tensor(float)"
        self._load_session()
        self._inspect_input()

    def _inspect_input(self) -> None:
        if self._session is None:
            return
        model_input = self._session.get_inputs()[0]
        self._input_type = str(getattr(model_input, "type", "tensor(float)"))
        shape = list(getattr(model_input, "shape", []) or [])
        if len(shape) == 4:
            # NCHW: [1, 3, H, W]; NHWC: [1, H, W, 3]
            if shape[1] in (1, 3):
                self._layout = "nchw"
                height, width = shape[2], shape[3]
            elif shape[3] in (1, 3):
                self._layout = "nhwc"
                height, width = shape[1], shape[2]
            else:
                self._layout = "nhwc"
                height, width = shape[1], shape[2]
            if isinstance(height, int) and isinstance(width, int) and height > 0 and width > 0:
                self._input_size = (height, width)
        LOG.info(
            "EfficientDet input: %s %s (%s)",
            self._layout,
            self._input_size,
            self._input_type,
        )

    @property
    def class_names(self) -> list[str]:
        return list(self._class_names)

    def detect(self, frame: np.ndarray) -> list[Detection]:
        if self._session is None:
            return []
        if frame is None or not isinstance(frame, np.ndarray) or frame.size == 0 or frame.ndim != 3:
            return []

        started = self._started()
        try:
            with self._lock:
                tensor = self._preprocess(frame)
                outputs = self._session.run(
                    self._output_names, {self._input_name: tensor}
                )
                detections = self._postprocess(outputs, frame.shape[:2])
            self._record_success(started)
            return detections
        except Exception as exc:
            self._record_error(started, exc)
            raise

    def detect_filtered(
        self,
        frame: np.ndarray,
        target_classes: Optional[list[str]] = None,
        min_confidence: Optional[float] = None,
    ) -> list[Detection]:
        detections = self.detect(frame)

        if target_classes:
            targets = set(target_classes)
            detections = [d for d in detections if d.class_name in targets]

        if min_confidence is not None:
            detections = [d for d in detections if d.confidence >= min_confidence]

        return detections

    def _preprocess(self, frame: np.ndarray) -> np.ndarray:
        target_h, target_w = self._input_size
        resized = cv2.resize(frame, (target_w, target_h), interpolation=cv2.INTER_LINEAR)
        rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB)

        if "uint8" in self._input_type:
            tensor = rgb.astype(np.uint8)
            if self._layout == "nchw":
                tensor = tensor.transpose(2, 0, 1)
            return np.ascontiguousarray(tensor[None, ...])

        tensor = rgb.astype(np.float32)
        if self._normalize:
            tensor /= 255.0
        if self._layout == "nchw":
            tensor = tensor.transpose(2, 0, 1)
        return np.ascontiguousarray(tensor[None, ...])

    def _postprocess(self, outputs: list[np.ndarray], original_shape: tuple[int, int]) -> list[Detection]:
        h, w = original_shape
        if len(outputs) >= 2:
            detections = self._postprocess_tf(outputs, h, w)
            if detections:
                return detections
        return self._postprocess_single(outputs[0], h, w)

    def _postprocess_tf(self, outputs: list[np.ndarray], height: int, width: int) -> list[Detection]:
        boxes: Optional[np.ndarray] = None
        classes: Optional[np.ndarray] = None
        scores: Optional[np.ndarray] = None
        count: Optional[np.ndarray] = None

        for name, raw in zip(self._output_names, outputs):
            array = np.asarray(raw)
            label = name.lower()
            if "box" in label:
                boxes = array.reshape(-1, 4)
            elif "class" in label:
                classes = array.reshape(-1)
            elif "score" in label:
                scores = array.reshape(-1)
            elif "num" in label or "count" in label:
                count = array.reshape(-1)

        # Fall back to shape heuristics when export names are opaque.
        for raw in outputs:
            array = np.asarray(raw)
            if boxes is None and array.ndim == 3 and array.shape[-1] == 4:
                boxes = array.reshape(-1, 4)
            elif array.ndim == 2 and array.shape[-1] == 1 and count is None:
                count = array.reshape(-1)
            elif array.ndim in (1, 2) and array.size > 1:
                flat = array.reshape(-1)
                if (
                    scores is None
                    and np.issubdtype(flat.dtype, np.floating)
                    and flat.size
                    and np.nanmin(flat) >= 0.0
                    and np.nanmax(flat) <= 1.0
                ):
                    scores = flat
                elif classes is None:
                    classes = flat

        if boxes is None or scores is None or classes is None:
            return []

        total = min(len(boxes), len(scores), len(classes))
        if count is not None and count.size:
            total = min(total, max(0, int(count.reshape(-1)[0])))
        if total <= 0:
            return []

        boxes = boxes[:total]
        scores = scores[:total]
        classes = classes[:total]

        normalized = float(np.nanmax(boxes)) <= 2.0
        if normalized:
            boxes = boxes.copy()
            boxes[:, [0, 2]] *= width
            boxes[:, [1, 3]] *= height

        offset = self._class_offset
        if offset is None:
            finite = classes[np.isfinite(classes)]
            offset = -1 if finite.size and float(np.nanmin(finite)) >= 1.0 else 0

        detections: list[Detection] = []
        for box, score, class_value in zip(boxes, scores, classes):
            confidence = float(score)
            if not np.isfinite(confidence) or confidence < self._conf_threshold:
                continue
            class_id = int(round(float(class_value))) + offset
            if class_id < 0:
                continue
            if self._classes is not None and class_id not in self._classes:
                continue
            detection = self._build_detection(box, class_id, confidence, width, height, "tf")
            if detection is not None:
                detections.append(detection)

        return _nms(detections, self._iou_threshold)

    def _postprocess_single(self, output: np.ndarray, height: int, width: int) -> list[Detection]:
        array = np.asarray(output)
        if array.ndim == 4 and array.shape[0] == 1:
            array = array[0]
        if array.ndim == 3:
            if array.shape[0] == 1:
                array = array[0]
            elif array.shape[1] == 1:
                array = array[:, 0, :]
            if array.shape[-1] not in (6, 7) and array.shape[0] in (6, 7):
                array = array.T
        if array.ndim != 2 or array.shape[-1] < 6:
            return []

        predictions = array
        scores = predictions[:, 4].astype(np.float32)
        columns = predictions.shape[1]
        if columns > 7:
            class_ids = np.argmax(predictions[:, 5:], axis=1)
        else:
            class_ids = np.rint(predictions[:, 5]).astype(np.int64)

        coords = predictions[:, :4].astype(np.float32)
        finite = coords[np.isfinite(coords)]
        normalized = finite.size > 0 and float(np.nanmax(np.abs(finite))) <= 2.0
        if normalized:
            coords = coords.copy()
            coords[:, [0, 2]] *= width
            coords[:, [1, 3]] *= height

        offset = self._class_offset or 0
        detections: list[Detection] = []
        for box, score, class_id in zip(coords, scores, class_ids):
            confidence = float(score)
            if not np.isfinite(confidence) or confidence < self._conf_threshold:
                continue
            mapped_id = int(class_id) + offset
            if mapped_id < 0:
                continue
            if self._classes is not None and mapped_id not in self._classes:
                continue
            detection = self._build_detection(box, mapped_id, confidence, width, height, "xyxy")
            if detection is not None:
                detections.append(detection)

        return _nms(detections, self._iou_threshold)

    def _build_detection(
        self,
        box: np.ndarray,
        class_id: int,
        confidence: float,
        width: int,
        height: int,
        box_format: str,
    ) -> Optional[Detection]:
        values = [float(value) for value in box[:4]]
        if not all(np.isfinite(values)):
            return None

        if box_format == "tf":
            y1, x1, y2, x2 = values
        else:
            x1, y1, x2, y2 = values

        x1 = max(0, min(width, int(x1)))
        y1 = max(0, min(height, int(y1)))
        x2 = max(0, min(width, int(x2)))
        y2 = max(0, min(height, int(y2)))
        if x2 <= x1 or y2 <= y1:
            return None

        return Detection(
            class_id=class_id,
            class_name=(
                self._class_names[class_id]
                if 0 <= class_id < len(self._class_names)
                else f"class_{class_id}"
            ),
            confidence=confidence,
            bbox=(x1, y1, x2 - x1, y2 - y1),
            center=(int((x1 + x2) / 2), int((y1 + y2) / 2)),
        )


class SAMSegmenter(OnnxDetectorBase):
    """Point/box prompted Segment Anything (SAM) ONNX encoder + decoder."""

    architecture = "sam"
    task = "segmentation"

    def __init__(
        self,
        encoder_path: str,
        decoder_path: Optional[str] = None,
        input_size: tuple[int, int] = (1024, 1024),
        mask_threshold: float = 0.0,
    ) -> None:
        super().__init__(encoder_path)
        self._decoder_path = str(decoder_path) if decoder_path else ""
        self._input_size = input_size
        self._mask_threshold = mask_threshold
        self._decoder: Optional[Any] = None
        self._load_session()
        self._load_decoder()

    def _load_decoder(self) -> None:
        if not self._decoder_path:
            LOG.warning(
                "SAM encoder loaded without a decoder; segmentation calls will "
                "report that a decoder model is required"
            )
            return
        if not os.path.exists(self._decoder_path):
            raise FileNotFoundError(f"SAM decoder not found: {self._decoder_path}")
        self._decoder = ort.InferenceSession(self._decoder_path, providers=_providers())
        LOG.info("Loaded SAM decoder: %s", self._decoder_path)

    @property
    def ready(self) -> bool:
        return self._session is not None and self._decoder is not None

    def segment(
        self,
        frame: np.ndarray,
        points: Optional[list[list[float]]] = None,
        labels: Optional[list[int]] = None,
        box: Optional[list[float]] = None,
    ) -> list[Segmentation]:
        if self._session is None or self._decoder is None:
            raise RuntimeError("SAM decoder model is required for segmentation")
        if frame is None or not isinstance(frame, np.ndarray) or frame.size == 0 or frame.ndim != 3:
            return []

        points = points or []
        if box and not points:
            points = [[box[0], box[1]], [box[2], box[3]]]
            labels = [2, 3]
        if not points:
            raise ValueError("At least one point or a box prompt is required")
        labels = labels or [1] * len(points)
        if len(labels) != len(points):
            raise ValueError("points and labels must have the same length")

        started = self._started()
        try:
            with self._lock:
                masks = self._segment_locked(frame, points, labels)
            self._record_success(started)
            return masks
        except Exception as exc:
            self._record_error(started, exc)
            raise

    def _segment_locked(
        self,
        frame: np.ndarray,
        points: list[list[float]],
        labels: list[int],
    ) -> list[Segmentation]:
        height, width = frame.shape[:2]
        target_h, target_w = self._input_size

        scale = min(target_w / width, target_h / height)
        new_w = max(1, int(round(width * scale)))
        new_h = max(1, int(round(height * scale)))
        pad_x = (target_w - new_w) // 2
        pad_y = (target_h - new_h) // 2

        resized = cv2.resize(frame, (new_w, new_h), interpolation=cv2.INTER_LINEAR)
        canvas = np.zeros((target_h, target_w, 3), dtype=np.uint8)
        canvas[pad_y:pad_y + new_h, pad_x:pad_x + new_w] = resized
        rgb = cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
        std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
        tensor = ((rgb - mean) / std).transpose(2, 0, 1)[None, ...]
        tensor = np.ascontiguousarray(tensor)

        embeddings = self._session.run([self._output_names[0]], {self._input_name: tensor})[0]

        transformed = [
            [(float(point[0]) * scale) + pad_x, (float(point[1]) * scale) + pad_y]
            for point in points
        ]
        coords = np.array([transformed], dtype=np.float32)
        point_labels = np.array([labels], dtype=np.float32)

        feed: dict[str, np.ndarray] = {}
        for model_input in self._decoder.get_inputs():
            name = model_input.name
            label = name.lower()
            input_type = str(getattr(model_input, "type", "tensor(float)"))
            if "embedding" in label:
                feed[name] = embeddings
            elif "point_coord" in label:
                feed[name] = coords
            elif "point_label" in label:
                feed[name] = point_labels
            elif "orig_im_size" in label:
                dtype = np.int64 if "int" in input_type else np.float32
                feed[name] = np.array([height, width], dtype=dtype)
            elif "mask_input" in label:
                feed[name] = np.zeros((1, 1, 256, 256), dtype=np.float32)
            elif "has_mask" in label:
                feed[name] = np.zeros((1,), dtype=np.float32)
            else:
                LOG.debug("Unsupported SAM decoder input %s; skipping", name)

        outputs = self._decoder.run(None, feed)
        masks_output = None
        score = 1.0
        for name, value in zip([output.name for output in self._decoder.get_outputs()], outputs):
            label = name.lower()
            if "mask" in label:
                masks_output = np.asarray(value)
            elif "iou" in label or "score" in label:
                try:
                    score = float(np.asarray(value).reshape(-1)[0])
                except Exception:
                    pass
        if masks_output is None:
            masks_output = np.asarray(outputs[0])

        mask = masks_output
        while mask.ndim > 2 and mask.shape[0] == 1:
            mask = mask[0]
        if mask.ndim == 3:
            mask = mask[0]
        if mask.ndim != 2:
            raise RuntimeError(f"Unexpected SAM mask shape: {masks_output.shape}")

        resized_mask = cv2.resize(
            mask.astype(np.float32),
            (width, height),
            interpolation=cv2.INTER_LINEAR,
        )
        binary = (resized_mask > self._mask_threshold).astype(np.uint8) * 255
        rows, cols = np.where(binary > 0)
        if rows.size == 0:
            bbox = (0, 0, 0, 0)
            area = 0
        else:
            x1, x2 = int(cols.min()), int(cols.max())
            y1, y2 = int(rows.min()), int(rows.max())
            bbox = (x1, y1, x2 - x1 + 1, y2 - y1 + 1)
            area = int(rows.size)

        return [Segmentation(
            mask=binary,
            score=score,
            bbox=bbox,
            width=width,
            height=height,
            area=area,
        )]


class AIDetectionManager:
    """Manages AI models for multiple cameras and architectures."""

    def __init__(self, models_dir: str = "models") -> None:
        self._models_dir = Path(models_dir)
        self._detectors: dict[str, Any] = {}
        self._metadata: dict[str, dict] = {}
        self._lock = threading.RLock()
        self._enabled = ONNX_AVAILABLE
        self._last_error = ""
        self._model_load_count = 0

    def _resolve_path(self, model_file: str) -> Path:
        path = Path(model_file)
        if path.is_absolute():
            return path
        return self._models_dir / path

    def load_model(
        self,
        name: str,
        model_file: str,
        architecture: str = "yolo",
        **kwargs,
    ) -> bool:
        """Load a detector/segmenter by architecture.

        ``architecture`` accepts ``yolo`` (default), ``efficientdet`` or
        ``sam``.  SAM requires ``decoder_file`` in addition to the encoder.
        """

        if not self._enabled:
            self._last_error = "onnxruntime not available"
            LOG.warning("AI detection disabled: onnxruntime not available")
            return False

        model_path = self._resolve_path(model_file)
        if not model_path.exists():
            self._last_error = f"Model file not found: {model_path}"
            LOG.error("Model file not found: %s", model_path)
            return False

        arch = architecture.strip().lower().replace("-", "").replace("_", "")
        kwargs = dict(kwargs)
        input_size = kwargs.pop("input_size", None)
        if input_size is not None:
            kwargs["input_size"] = tuple(int(value) for value in input_size)
        class_names = kwargs.pop("class_names", None)
        if isinstance(class_names, str):
            class_names = self._read_class_names(class_names)
        if class_names is not None:
            kwargs["class_names"] = class_names

        try:
            decoder_path: Optional[Path] = None
            if arch in {"yolo", "yolov8", "yolov10", "ultralytics"}:
                detector = YOLODetector(str(model_path), **kwargs)
                task = "detection"
            elif arch in {"efficientdet", "efficientdetlite", "efficientnet"}:
                detector = EfficientDetDetector(str(model_path), **kwargs)
                task = "detection"
            elif arch in {"sam", "segmentanything", "mobilesam"}:
                decoder_file = kwargs.pop("decoder_file", None)
                decoder_path = self._resolve_path(str(decoder_file)) if decoder_file else None
                detector = SAMSegmenter(
                    str(model_path),
                    str(decoder_path) if decoder_path else None,
                    **kwargs,
                )
                task = "segmentation"
            else:
                raise ValueError(
                    f"Unsupported architecture '{architecture}'. "
                    "Use yolo, efficientdet or sam."
                )

            with self._lock:
                old = self._detectors.get(name)
                self._detectors[name] = detector
                self._metadata[name] = {
                    "name": name,
                    "architecture": detector.architecture,
                    "task": task,
                    "model_file": str(model_path),
                    "decoder_file": str(decoder_path) if decoder_path else "",
                    "loaded_at": time.time(),
                }
                self._model_load_count += 1
            if old is not None:
                LOG.info("Replaced AI model '%s'", name)
            LOG.info("Loaded AI model '%s' (%s) from %s", name, architecture, model_path)
            return True
        except Exception as exc:
            self._last_error = f"{type(exc).__name__}: {exc}"
            LOG.exception("Failed to load AI model '%s' (%s)", name, architecture)
            return False

    @staticmethod
    def _read_class_names(path: str) -> Optional[list[str]]:
        try:
            with open(path, "r", encoding="utf-8") as handle:
                names = [line.strip() for line in handle if line.strip()]
            return names or None
        except OSError:
            LOG.warning("Could not read class names from %s", path)
            return None

    def unload_model(self, name: str) -> None:
        with self._lock:
            self._detectors.pop(name, None)
            self._metadata.pop(name, None)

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
        if getattr(detector, "task", "detection") != "detection":
            LOG.warning("Model '%s' is not a detection model", model)
            return []

        try:
            if hasattr(detector, "detect_filtered"):
                return detector.detect_filtered(frame, target_classes, min_confidence)
            return detector.detect(frame)
        except Exception as exc:
            self._last_error = f"Model '{model}': {type(exc).__name__}: {exc}"
            LOG.exception("AI inference failed for model '%s'", model)
            return []

    def detect_person(self, frame: np.ndarray, model: str = "yolov8n", min_confidence: float = 0.5) -> list[Detection]:
        return self.detect(frame, model, target_classes=["person"], min_confidence=min_confidence)

    def detect_vehicle(self, frame: np.ndarray, model: str = "yolov8n", min_confidence: float = 0.4) -> list[Detection]:
        return self.detect(frame, model, target_classes=["car", "motorcycle", "bus", "truck"], min_confidence=min_confidence)

    def detect_animal(self, frame: np.ndarray, model: str = "yolov8n", min_confidence: float = 0.4) -> list[Detection]:
        return self.detect(frame, model, target_classes=["bird", "cat", "dog", "horse", "sheep", "cow"], min_confidence=min_confidence)

    def detect_all(self, frame: np.ndarray, model: str = "yolov8n", min_confidence: float = 0.4) -> dict[str, list[Detection]]:
        detections = self.detect(frame, model, min_confidence=min_confidence)
        vehicle_names = {"car", "motorcycle", "bus", "truck"}
        animal_names = {"bird", "cat", "dog", "horse", "sheep", "cow"}
        person = [d for d in detections if d.class_name == "person"]
        vehicles = [d for d in detections if d.class_name in vehicle_names]
        animals = [d for d in detections if d.class_name in animal_names]
        other = [
            d for d in detections
            if d.class_name != "person"
            and d.class_name not in vehicle_names
            and d.class_name not in animal_names
        ]
        return {"person": person, "vehicle": vehicles, "animal": animals, "other": other}

    def segment(
        self,
        frame: np.ndarray,
        model: str = "sam",
        points: Optional[list[list[float]]] = None,
        labels: Optional[list[int]] = None,
        box: Optional[list[float]] = None,
    ) -> list[Segmentation]:
        with self._lock:
            segmenter = self._detectors.get(model)
        if segmenter is None or getattr(segmenter, "task", "") != "segmentation":
            return []
        try:
            return segmenter.segment(frame, points=points, labels=labels, box=box)
        except Exception as exc:
            self._last_error = f"Model '{model}': {type(exc).__name__}: {exc}"
            LOG.exception("AI segmentation failed for model '%s'", model)
            return []

    def get_available_models(self) -> list[str]:
        with self._lock:
            return list(self._detectors.keys())

    def list_models(self) -> list[dict]:
        with self._lock:
            items = []
            for name, detector in self._detectors.items():
                metadata = dict(self._metadata.get(name, {}))
                metadata["stats"] = detector.stats
                items.append(metadata)
            return items

    def get_supported_architectures(self) -> list[dict]:
        return [dict(item) for item in SUPPORTED_ARCHITECTURES]

    def discover_models(self) -> list[dict]:
        """List ONNX files available in the models directory."""

        try:
            paths = sorted(self._models_dir.glob("*.onnx"))
        except OSError:
            return []

        discovered = []
        for path in paths:
            lower = path.name.lower()
            if "efficientdet" in lower:
                architecture = "efficientdet"
            elif "sam" in lower:
                architecture = "sam"
            else:
                architecture = "yolo"
            discovered.append({
                "name": path.stem,
                "file": path.name,
                "path": str(path),
                "architecture": architecture,
                "size_bytes": path.stat().st_size if path.exists() else 0,
                "loaded": path.stem in self._detectors,
            })
        return discovered

    def status(self) -> dict:
        with self._lock:
            loaded = list(self._detectors.keys())
        return {
            "enabled": self._enabled,
            "onnxruntime": ONNX_AVAILABLE,
            "models_dir": str(self._models_dir),
            "loaded": loaded,
            "model_count": len(loaded),
            "model_load_count": self._model_load_count,
            "last_error": self._last_error,
            "architectures": self.get_supported_architectures(),
            "models": self.list_models(),
            "files": self.discover_models(),
        }

    def is_available(self) -> bool:
        return self._enabled


def download_yolo_model(model_name: str = "yolov8n", output_dir: str = "models") -> bool:
    """Download a YOLO ONNX model from the Ultralytics GitHub releases."""

    Path(output_dir).mkdir(parents=True, exist_ok=True)
    output_path = Path(output_dir) / f"{model_name}.onnx"

    if output_path.exists():
        LOG.info("Model already exists: %s", output_path)
        return True

    url = f"https://github.com/ultralytics/assets/releases/download/v8.4.0/{model_name}.onnx"

    try:
        LOG.info("Downloading %s from %s", model_name, url)
        # The bundled model download intentionally follows the upstream asset
        # host; keep the historical unverified context for compatibility with
        # appliances that have an outdated CA bundle.
        ssl._create_default_https_context = ssl._create_unverified_context
        urllib.request.urlretrieve(url, output_path)
        LOG.info("Downloaded %s to %s", model_name, output_path)
        return True
    except Exception as exc:
        LOG.error("Failed to download model: %s", exc)
        return False
