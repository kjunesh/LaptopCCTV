"""v3 API routers for multi-camera, scheduling, AI detection, cloud backup, and webhooks."""

from __future__ import annotations

import logging
from typing import Any, Literal, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ValidationError

from ..config import clear_setup_token
from ..security import get_current_user, require_admin
from ..models import User
from ..settings_store import (
    CameraV3Settings,
    CameraProfileSettings,
    CameraGroupSettings,
    ScheduleSettings,
    ActionRuleSettings,
    CloudBackupSettings,
    WebhookSettings,
)

LOG = logging.getLogger("laptopcctv.routers.v3")


def get_services(request: Request):
    return request.app.state.services


def _require_setup_token(services, token: str) -> None:
    """Validate the one-time setup token used by first-run endpoints."""
    security = getattr(services, "security", None)
    if security is None or not security.validate_setup_token(token):
        raise HTTPException(status_code=403, detail="Invalid setup token")


class CameraTestRequest(BaseModel):
    type: Literal["local", "ip", "virtual", "composite"] = "local"
    source: str
    backend: Literal["auto", "dshow", "msmf", "any", "rtsp", "http", "onvif"] = "auto"


router = APIRouter(prefix="/api/v3", tags=["v3"], dependencies=[Depends(require_admin)])
# The setup wizard runs before any user exists, so it is protected by the
# first-run setup token instead of the admin session.
wizard_router = APIRouter(prefix="/api/v3", tags=["v3-wizard"])


# ============================================================
# Cameras
# ============================================================

@router.get("/cameras")
async def list_cameras(services = Depends(get_services)):
    """List all cameras with their status."""
    cameras = services.multi_cam.list_cameras()
    statuses = services.multi_cam.get_all_status()
    status_map = {s["id"]: s for s in statuses}
    result = []
    for cam in cameras:
        cam_dict = cam.__dict__ if hasattr(cam, '__dict__') else cam
        cam_dict = dict(cam_dict) if isinstance(cam_dict, dict) else {}
        cam_dict["status"] = status_map.get(cam.id, {})
        result.append(cam_dict)
    return {"cameras": result}


@router.get("/cameras/metrics")
async def cameras_metrics(
    include_history: bool = Query(False),
    services = Depends(get_services),
):
    """Per-camera CPU/memory metrics and recent capture errors."""
    try:
        return {
            "summary": services.multi_cam.resource_summary(),
            "cameras": services.multi_cam.get_all_metrics(include_history=include_history),
        }
    except Exception as exc:
        LOG.exception("Failed to collect camera metrics")
        raise HTTPException(status_code=500, detail=f"Failed to collect camera metrics: {exc}")


@router.post("/cameras")
async def add_camera(
    camera: CameraV3Settings,
    services = Depends(get_services),
    user: User = Depends(get_current_user),
):
    """Add a new camera."""
    if len(services.multi_cam.list_cameras()) >= 4:
        raise HTTPException(status_code=400, detail="At most 4 cameras are supported")
    from ..camera_sources import CameraType, CameraBackend
    try:
        cam_id = services.multi_cam.add_camera(
            name=camera.name,
            type=CameraType(camera.type),
            source=camera.source,
            backend=CameraBackend(camera.backend),
            width=camera.width,
            height=camera.height,
            fps=camera.fps,
            enabled=camera.enabled,
            settings=camera,
        )
        return {"ok": True, "camera_id": cam_id}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/cameras/{cam_id}")
async def get_camera(cam_id: str, services = Depends(get_services)):
    """Get camera details."""
    cam = services.multi_cam.get_camera(cam_id)
    if not cam:
        raise HTTPException(status_code=404, detail="Camera not found")
    info = services.multi_cam.get_camera_info(cam_id)
    status = cam.status()
    return {
        "camera": info.__dict__ if info else {},
        "settings": cam.settings.__dict__,
        "status": status,
    }


@router.patch("/cameras/{cam_id}")
async def update_camera(
    cam_id: str,
    patch: dict[str, Any] = Body(...),
    services = Depends(get_services),
    user: User = Depends(get_current_user),
):
    """Update camera settings."""
    cam = services.multi_cam.get_camera(cam_id)
    if not cam:
        raise HTTPException(status_code=404, detail="Camera not found")

    data = cam.settings.model_dump()
    data.update({key: value for key, value in patch.items() if key != "id"})
    try:
        validated = CameraV3Settings.model_validate(data)
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if not services.multi_cam.update_camera(cam_id, validated.model_dump()):
        raise HTTPException(status_code=404, detail="Camera not found")
    return {"ok": True}


@router.delete("/cameras/{cam_id}")
async def delete_camera(
    cam_id: str,
    services = Depends(get_services),
    user: User = Depends(get_current_user),
):
    """Delete a camera."""
    if not services.multi_cam.remove_camera(cam_id):
        raise HTTPException(status_code=404, detail="Camera not found")
    return {"ok": True}


@router.post("/cameras/{cam_id}/restart")
async def restart_camera(cam_id: str, services = Depends(get_services)):
    """Restart a camera."""
    if not services.multi_cam.restart_camera(cam_id):
        raise HTTPException(status_code=404, detail="Camera not found")
    return {"ok": True}


@router.post("/cameras/{cam_id}/snapshot")
async def camera_snapshot(cam_id: str, quality: int = Query(90, ge=40, le=95), services = Depends(get_services)):
    """Capture a snapshot from a camera."""
    cam = services.multi_cam.get_camera(cam_id)
    if not cam:
        raise HTTPException(status_code=404, detail="Camera not found")
    jpeg = cam.snapshot_jpeg(quality=quality)
    if not jpeg:
        raise HTTPException(status_code=503, detail="Camera not ready")
    return Response(content=jpeg, media_type="image/jpeg")


@router.post("/cameras/{cam_id}/profile/{profile_id}")
async def apply_camera_profile(cam_id: str, profile_id: str, services = Depends(get_services)):
    """Apply a profile to a camera."""
    if not services.multi_cam.apply_profile(cam_id, profile_id):
        raise HTTPException(status_code=404, detail="Camera or profile not found")
    return {"ok": True}


@router.get("/cameras/discover/local")
async def discover_local_cameras(backend: str = Query("auto"), services = Depends(get_services)):
    """Discover local cameras."""
    from ..camera_sources import CameraBackend
    cameras = services.multi_cam.discover_local_cameras(CameraBackend(backend))
    return {"cameras": [cam.__dict__ for cam in cameras]}


@router.get("/cameras/discover/onvif")
async def discover_onvif_cameras(timeout: float = Query(5.0, ge=1, le=30), services = Depends(get_services)):
    """Discover ONVIF cameras on the network."""
    devices = services.multi_cam.discover_onvif_cameras(timeout)
    return {"cameras": [d.__dict__ for d in devices]}


@router.post("/cameras/test")
async def test_camera_source(
    payload: CameraTestRequest,
    services = Depends(get_services),
):
    """Test a camera source."""
    from ..camera_sources import CameraType, CameraBackend
    result = services.multi_cam.test_camera_source(
        CameraType(payload.type), payload.source, CameraBackend(payload.backend)
    )
    return result


# ============================================================
# Camera Groups
# ============================================================

@router.get("/groups")
async def list_groups(services = Depends(get_services)):
    """List camera groups."""
    groups = services.multi_cam.get_groups()
    return {"groups": [g.__dict__ for g in groups]}


@router.post("/groups")
async def create_group(
    group: CameraGroupSettings,
    services = Depends(get_services),
    user: User = Depends(get_current_user),
):
    """Create a camera group."""
    group_id = services.multi_cam.add_group(group)
    return {"ok": True, "group_id": group_id}


@router.patch("/groups/{group_id}")
async def update_group(
    group_id: str,
    patch: dict[str, Any] = Body(...),
    services = Depends(get_services),
    user: User = Depends(get_current_user),
):
    """Update a camera group."""
    if not services.multi_cam.update_group(group_id, patch):
        raise HTTPException(status_code=404, detail="Group not found")
    return {"ok": True}


@router.delete("/groups/{group_id}")
async def delete_group(group_id: str, services = Depends(get_services), user: User = Depends(get_current_user)):
    """Delete a camera group."""
    if not services.multi_cam.delete_group(group_id):
        raise HTTPException(status_code=404, detail="Group not found")
    return {"ok": True}


# ============================================================
# Camera Profiles
# ============================================================

@router.get("/profiles")
async def list_profiles(services = Depends(get_services)):
    """List camera profiles."""
    profiles = services.multi_cam.get_profiles()
    return {"profiles": [p.__dict__ for p in profiles]}


@router.post("/profiles")
async def create_profile(
    profile: CameraProfileSettings,
    services = Depends(get_services),
    user: User = Depends(get_current_user),
):
    """Create a camera profile."""
    profile_id = services.multi_cam.add_profile(profile)
    return {"ok": True, "profile_id": profile_id}


@router.patch("/profiles/{profile_id}")
async def update_profile(
    profile_id: str,
    patch: dict[str, Any] = Body(...),
    services = Depends(get_services),
    user: User = Depends(get_current_user),
):
    """Update a camera profile."""
    if not services.multi_cam.update_profile(profile_id, patch):
        raise HTTPException(status_code=404, detail="Profile not found")
    return {"ok": True}


@router.delete("/profiles/{profile_id}")
async def delete_profile(profile_id: str, services = Depends(get_services), user: User = Depends(get_current_user)):
    """Delete a camera profile."""
    if not services.multi_cam.delete_profile(profile_id):
        raise HTTPException(status_code=404, detail="Profile not found")
    return {"ok": True}


# ============================================================
# Schedules
# ============================================================

@router.get("/schedules")
async def list_schedules(services = Depends(get_services)):
    """List all schedules as plain JSON (APScheduler triggers are not serializable)."""
    runtime = services.settings.get()
    jobs = {job.id: job for job in services.scheduler.get_schedules()}
    items = []
    for sid, schedule in runtime.schedules.items():
        item = schedule.model_dump() if hasattr(schedule, "model_dump") else dict(schedule)
        job = jobs.get(sid)
        if job is not None and job.next_run is not None:
            item["next_run"] = job.next_run.isoformat()
        items.append(item)
    return {"schedules": items}


@router.post("/schedules")
async def create_schedule(
    schedule: ScheduleSettings,
    services = Depends(get_services),
    user: User = Depends(get_current_user),
):
    """Create a schedule."""
    if not services.scheduler.add_schedule(schedule):
        raise HTTPException(status_code=400, detail="Failed to add schedule")
    runtime = services.settings.get()
    schedules = {sid: s.model_dump() for sid, s in runtime.schedules.items()}
    schedules[schedule.id] = schedule.model_dump()
    services.settings.update({"schedules": schedules}, replace={"schedules"})
    return {"ok": True, "schedule_id": schedule.id}


@router.patch("/schedules/{schedule_id}")
async def update_schedule(
    schedule_id: str,
    patch: dict[str, Any] = Body(...),
    services = Depends(get_services),
    user: User = Depends(get_current_user),
):
    """Update a schedule."""
    runtime = services.settings.get()
    existing = runtime.schedules.get(schedule_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Schedule not found")

    schedule = existing.model_copy(deep=True)
    for key, value in patch.items():
        if hasattr(schedule, key):
            setattr(schedule, key, value)
    schedule = ScheduleSettings.model_validate(schedule.model_dump())

    # Re-register the APScheduler job so cron/name/type changes take effect.
    if not services.scheduler.add_schedule(schedule):
        raise HTTPException(status_code=400, detail="Invalid schedule")

    schedules = {sid: s.model_dump() for sid, s in runtime.schedules.items()}
    schedules[schedule_id] = schedule.model_dump()
    services.settings.update({"schedules": schedules}, replace={"schedules"})
    return {"ok": True}


@router.delete("/schedules/{schedule_id}")
async def delete_schedule(schedule_id: str, services = Depends(get_services), user: User = Depends(get_current_user)):
    """Delete a schedule."""
    if not services.scheduler.remove_schedule(schedule_id):
        raise HTTPException(status_code=404, detail="Schedule not found")
    runtime = services.settings.get()
    schedules = {sid: s.model_dump() for sid, s in runtime.schedules.items() if sid != schedule_id}
    services.settings.update({"schedules": schedules}, replace={"schedules"})
    return {"ok": True}


@router.post("/schedules/{schedule_id}/enable")
async def enable_schedule(schedule_id: str, enabled: bool = Query(True), services = Depends(get_services)):
    """Enable or disable a schedule."""
    if not services.scheduler.enable_schedule(schedule_id, enabled):
        raise HTTPException(status_code=404, detail="Schedule not found")
    runtime = services.settings.get()
    schedule = runtime.schedules.get(schedule_id)
    if schedule:
        schedules = {sid: s.model_dump() for sid, s in runtime.schedules.items()}
        schedules[schedule_id] = schedule.model_copy(update={"enabled": enabled}).model_dump()
        services.settings.update({"schedules": schedules}, replace={"schedules"})
    return {"ok": True}


@router.post("/schedules/{schedule_id}/run")
async def run_schedule_now(schedule_id: str, services = Depends(get_services)):
    """Run a schedule immediately."""
    if not services.scheduler.run_schedule_now(schedule_id):
        raise HTTPException(status_code=404, detail="Schedule not found")
    return {"ok": True}


# ============================================================
# Action Rules
# ============================================================

@router.get("/rules")
async def list_rules(services = Depends(get_services)):
    """List all action rules."""
    rules = services.rules_engine.get_rules()
    return {"rules": [r.__dict__ for r in rules]}


@router.post("/rules")
async def create_rule(
    rule: ActionRuleSettings,
    services = Depends(get_services),
    user: User = Depends(get_current_user),
):
    """Create an action rule."""
    services.rules_engine.add_rule(rule)
    runtime = services.settings.get()
    rules = {rid: r.model_dump() for rid, r in runtime.rules.items()}
    rules[rule.id] = rule.model_dump()
    services.settings.update({"rules": rules}, replace={"rules"})
    return {"ok": True, "rule_id": rule.id}


@router.patch("/rules/{rule_id}")
async def update_rule(
    rule_id: str,
    patch: dict[str, Any] = Body(...),
    services = Depends(get_services),
    user: User = Depends(get_current_user),
):
    """Update an action rule."""
    runtime = services.settings.get()
    existing = runtime.rules.get(rule_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Rule not found")

    rule = existing.model_copy(deep=True)
    for key, value in patch.items():
        if hasattr(rule, key):
            setattr(rule, key, value)
    rule = ActionRuleSettings.model_validate(rule.model_dump())

    rules = {rid: r.model_copy(deep=True) for rid, r in runtime.rules.items()}
    rules[rule_id] = rule
    services.rules_engine.load_rules(rules)
    services.settings.update(
        {"rules": {rid: r.model_dump() for rid, r in rules.items()}},
        replace={"rules"},
    )
    return {"ok": True}


@router.delete("/rules/{rule_id}")
async def delete_rule(rule_id: str, services = Depends(get_services), user: User = Depends(get_current_user)):
    """Delete an action rule."""
    if not services.rules_engine.remove_rule(rule_id):
        raise HTTPException(status_code=404, detail="Rule not found")
    runtime = services.settings.get()
    rules = {rid: r.model_dump() for rid, r in runtime.rules.items() if rid != rule_id}
    services.settings.update({"rules": rules}, replace={"rules"})
    return {"ok": True}


@router.post("/rules/{rule_id}/enable")
async def enable_rule(rule_id: str, enabled: bool = Query(True), services = Depends(get_services)):
    """Enable or disable a rule."""
    if not services.rules_engine.enable_rule(rule_id, enabled):
        raise HTTPException(status_code=404, detail="Rule not found")
    return {"ok": True}


# ============================================================
# AI Detection
# ============================================================

@router.get("/ai/models")
async def list_ai_models(services = Depends(get_services)):
    """List loaded AI models."""
    try:
        status = services.ai_detection.status()
        # Backward-compatible shape: older clients expect {"models": ["name", ...]}.
        status["models"] = status.get("loaded", [])
        status["model_details"] = services.ai_detection.list_models()
        return status
    except Exception as exc:
        LOG.exception("Failed to read AI model status")
        raise HTTPException(status_code=500, detail=f"Failed to read AI model status: {exc}")


@router.get("/ai/architectures")
async def list_ai_architectures(services = Depends(get_services)):
    """List supported AI model architectures/families."""
    return {"architectures": services.ai_detection.get_supported_architectures()}


@router.post("/ai/models")
async def load_ai_model(
    name: str,
    model_file: str,
    architecture: str = "yolo",
    input_size: list[int] = Body([640, 640]),
    conf_threshold: float = Body(0.4),
    iou_threshold: float = Body(0.45),
    decoder_file: Optional[str] = Body(None),
    mask_threshold: float = Body(0.0),
    services = Depends(get_services),
    user: User = Depends(get_current_user),
):
    """Load an AI model (YOLO, EfficientDet, or SAM)."""
    try:
        kwargs: dict[str, Any] = {
            "input_size": tuple(input_size),
            "conf_threshold": conf_threshold,
            "iou_threshold": iou_threshold,
        }
        if decoder_file:
            kwargs["decoder_file"] = decoder_file
        if architecture.lower() in {"sam", "segmentanything", "mobilesam"}:
            kwargs["mask_threshold"] = mask_threshold
        success = services.ai_detection.load_model(name, model_file, architecture=architecture, **kwargs)
    except Exception as exc:
        LOG.exception("Failed to load AI model %s", name)
        raise HTTPException(status_code=500, detail=f"Failed to load AI model: {exc}")
    if not success:
        detail = services.ai_detection.status().get("last_error") or "Failed to load model"
        raise HTTPException(status_code=400, detail=detail)
    return {"ok": True, "status": services.ai_detection.status()}


@router.delete("/ai/models/{name}")
async def unload_ai_model(name: str, services = Depends(get_services), user: User = Depends(get_current_user)):
    """Unload an AI model."""
    services.ai_detection.unload_model(name)
    return {"ok": True}


@router.post("/ai/detect")
async def ai_detect(
    camera_id: str,
    model: str = "yolov8n",
    target_classes: Optional[list[str]] = None,
    min_confidence: Optional[float] = None,
    services = Depends(get_services),
):
    """Run AI detection on current frame from camera."""
    cam = services.multi_cam.get_camera(camera_id)
    if not cam:
        raise HTTPException(status_code=404, detail="Camera not found")

    frame = cam.current_frame()
    if frame is None:
        raise HTTPException(status_code=503, detail="No frame available")

    detections = services.ai_detection.detect(
        frame, model, target_classes, min_confidence
    )
    return {"detections": [d.as_dict() for d in detections]}


@router.post("/ai/detect/person")
async def ai_detect_person(
    camera_id: str,
    model: str = "yolov8n",
    min_confidence: float = 0.5,
    services = Depends(get_services),
):
    """Detect persons in camera frame."""
    cam = services.multi_cam.get_camera(camera_id)
    if not cam:
        raise HTTPException(status_code=404, detail="Camera not found")

    frame = cam.current_frame()
    if frame is None:
        raise HTTPException(status_code=503, detail="No frame available")

    detections = services.ai_detection.detect_person(frame, model, min_confidence)
    return {"detections": [d.as_dict() for d in detections]}


@router.post("/ai/detect/vehicle")
async def ai_detect_vehicle(
    camera_id: str,
    model: str = "yolov8n",
    min_confidence: float = 0.4,
    services = Depends(get_services),
):
    """Detect vehicles in camera frame."""
    cam = services.multi_cam.get_camera(camera_id)
    if not cam:
        raise HTTPException(status_code=404, detail="Camera not found")

    frame = cam.current_frame()
    if frame is None:
        raise HTTPException(status_code=503, detail="No frame available")

    detections = services.ai_detection.detect_vehicle(frame, model, min_confidence)
    return {"detections": [d.as_dict() for d in detections]}


@router.post("/ai/detect/animal")
async def ai_detect_animal(
    camera_id: str,
    model: str = "yolov8n",
    min_confidence: float = 0.4,
    services = Depends(get_services),
):
    """Detect animals in camera frame."""
    cam = services.multi_cam.get_camera(camera_id)
    if not cam:
        raise HTTPException(status_code=404, detail="Camera not found")

    frame = cam.current_frame()
    if frame is None:
        raise HTTPException(status_code=503, detail="No frame available")

    detections = services.ai_detection.detect_animal(frame, model, min_confidence)
    return {"detections": [d.as_dict() for d in detections]}


@router.post("/ai/segment")
async def ai_segment(
    camera_id: str,
    model: str = "sam",
    points: Optional[list[list[float]]] = Body(None),
    labels: Optional[list[int]] = Body(None),
    box: Optional[list[float]] = Body(None),
    services = Depends(get_services),
):
    """Run SAM-style segmentation on the current camera frame."""
    cam = services.multi_cam.get_camera(camera_id)
    if not cam:
        raise HTTPException(status_code=404, detail="Camera not found")

    frame = cam.current_frame()
    if frame is None:
        raise HTTPException(status_code=503, detail="No frame available")

    try:
        masks = services.ai_detection.segment(frame, model=model, points=points, labels=labels, box=box)
    except Exception as exc:
        LOG.exception("AI segmentation failed")
        raise HTTPException(status_code=500, detail=f"AI segmentation failed: {exc}")
    return {"masks": [m.as_dict() for m in masks]}


# ============================================================
# Cloud Backup
# ============================================================

@router.get("/backup")
async def list_backups(services = Depends(get_services)):
    """List cloud backup configurations."""
    backups = []
    for backup_id, backup in services.cloud_backup._backups.items():
        backups.append({
            "id": backup_id,
            "type": backup.type,
            "enabled": backup.enabled,
            "schedule_cron": backup.schedule_cron,
            "last_run": backup.last_run,
            "last_status": backup.last_status,
        })
    return {"backups": backups}


@router.post("/backup")
async def create_backup(
    backup: CloudBackupSettings,
    services = Depends(get_services),
    user: User = Depends(get_current_user),
):
    """Create a cloud backup configuration."""
    services.cloud_backup.add_backup(backup)
    runtime = services.settings.get()
    backups = {bid: b.model_dump() for bid, b in runtime.backup.items()}
    backups[backup.id] = backup.model_dump()
    services.settings.update({"backup": backups}, replace={"backup"})
    return {"ok": True, "backup_id": backup.id}


@router.patch("/backup/{backup_id}")
async def update_backup(
    backup_id: str,
    patch: dict[str, Any] = Body(...),
    services = Depends(get_services),
    user: User = Depends(get_current_user),
):
    """Update a cloud backup configuration."""
    runtime = services.settings.get()
    existing = runtime.backup.get(backup_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Backup not found")

    backup = existing.model_copy(deep=True)
    for key, value in patch.items():
        if hasattr(backup, key):
            setattr(backup, key, value)
    backup = CloudBackupSettings.model_validate(backup.model_dump())

    backups = {bid: b.model_copy(deep=True) for bid, b in runtime.backup.items()}
    backups[backup_id] = backup
    services.cloud_backup.load_backups(backups)
    services.settings.update(
        {"backup": {bid: b.model_dump() for bid, b in backups.items()}},
        replace={"backup"},
    )
    return {"ok": True}


@router.delete("/backup/{backup_id}")
async def delete_backup(backup_id: str, services = Depends(get_services), user: User = Depends(get_current_user)):
    """Delete a cloud backup configuration."""
    if not services.cloud_backup.remove_backup(backup_id):
        raise HTTPException(status_code=404, detail="Backup not found")
    runtime = services.settings.get()
    backups = {bid: b.model_dump() for bid, b in runtime.backup.items() if bid != backup_id}
    services.settings.update({"backup": backups}, replace={"backup"})
    return {"ok": True}


@router.post("/backup/{backup_id}/run")
async def run_backup_now(backup_id: str, services = Depends(get_services)):
    """Run a backup immediately."""
    result = services.cloud_backup.run_backup_now(backup_id)
    return result.__dict__


# ============================================================
# Webhooks
# ============================================================

@router.get("/webhooks")
async def list_webhooks(services = Depends(get_services)):
    """List webhook configurations."""
    webhooks = []
    for webhook_id, webhook in services.webhook_manager._webhooks.items():
        webhooks.append({
            "id": webhook_id,
            "name": webhook.name,
            "url": webhook.url,
            "events": webhook.events,
            "enabled": webhook.enabled,
        })
    return {"webhooks": webhooks}


@router.post("/webhooks")
async def create_webhook(
    webhook: WebhookSettings,
    services = Depends(get_services),
    user: User = Depends(get_current_user),
):
    """Create a webhook configuration."""
    services.webhook_manager.add_webhook(webhook)
    runtime = services.settings.get()
    webhooks = {wid: w.model_dump() for wid, w in runtime.webhooks.items()}
    webhooks[webhook.id] = webhook.model_dump()
    services.settings.update({"webhooks": webhooks}, replace={"webhooks"})
    return {"ok": True, "webhook_id": webhook.id}


@router.patch("/webhooks/{webhook_id}")
async def update_webhook(
    webhook_id: str,
    patch: dict[str, Any] = Body(...),
    services = Depends(get_services),
    user: User = Depends(get_current_user),
):
    """Update a webhook configuration."""
    runtime = services.settings.get()
    existing = runtime.webhooks.get(webhook_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Webhook not found")

    webhook = existing.model_copy(deep=True)
    for key, value in patch.items():
        if hasattr(webhook, key):
            setattr(webhook, key, value)
    webhook = WebhookSettings.model_validate(webhook.model_dump())

    webhooks = {wid: w.model_copy(deep=True) for wid, w in runtime.webhooks.items()}
    webhooks[webhook_id] = webhook
    services.webhook_manager.load_webhooks(webhooks)
    services.settings.update(
        {"webhooks": {wid: w.model_dump() for wid, w in webhooks.items()}},
        replace={"webhooks"},
    )
    return {"ok": True}


@router.delete("/webhooks/{webhook_id}")
async def delete_webhook(webhook_id: str, services = Depends(get_services), user: User = Depends(get_current_user)):
    """Delete a webhook configuration."""
    if not services.webhook_manager.remove_webhook(webhook_id):
        raise HTTPException(status_code=404, detail="Webhook not found")
    runtime = services.settings.get()
    webhooks = {wid: w.model_dump() for wid, w in runtime.webhooks.items() if wid != webhook_id}
    services.settings.update({"webhooks": webhooks}, replace={"webhooks"})
    return {"ok": True}


# ============================================================
# Setup Wizard
# ============================================================

@wizard_router.get("/wizard/status")
async def wizard_status(services = Depends(get_services)):
    """Get setup wizard status."""
    setup_required = not services.security.has_users()
    wizard = getattr(services, 'wizard', None)
    if not wizard:
        return {
            "completed": True,
            "step": 0,
            "total_steps": 11,
            "progress": 100,
            "setup_required": setup_required,
        }

    return {
        "completed": wizard.is_completed,
        "step": wizard.step,
        "total_steps": wizard.total_steps,
        "progress": wizard.progress,
        "current_step_info": wizard.get_step_info(wizard.step + 1),
        "setup_required": setup_required,
    }


@wizard_router.get("/wizard/token")
async def wizard_check_token(
    token: str = Query(""),
    services = Depends(get_services),
):
    """Check a setup token without side effects.

    The first-run page calls this before reusing a token cached in the
    browser, so an old token from a previous installation is discarded
    instead of being submitted and rejected with "invalid setup token".
    """

    has_users = services.security.has_users()
    token_valid = (not has_users) and services.security.validate_setup_token(token)
    return {
        "valid": bool(token_valid),
        "setup_required": not has_users,
    }


@wizard_router.get("/wizard/cameras/discover/local")
async def wizard_discover_local_cameras(
    backend: str = Query("auto"),
    token: str = Query(""),
    services = Depends(get_services),
):
    """Discover local cameras during first-run setup."""
    _require_setup_token(services, token)
    from ..camera_sources import CameraBackend

    cameras = services.multi_cam.discover_local_cameras(CameraBackend(backend))
    return {"cameras": [cam.as_dict() for cam in cameras]}


@wizard_router.get("/wizard/cameras/discover/onvif")
async def wizard_discover_onvif_cameras(
    timeout: float = Query(5.0, ge=1, le=30),
    token: str = Query(""),
    services = Depends(get_services),
):
    """Discover ONVIF cameras during first-run setup."""
    _require_setup_token(services, token)
    devices = services.multi_cam.discover_onvif_cameras(timeout)
    return {"cameras": [d.__dict__ for d in devices]}


@wizard_router.post("/wizard/cameras/test")
async def wizard_test_camera_source(
    payload: CameraTestRequest,
    token: str = Query(""),
    services = Depends(get_services),
):
    """Test a camera source before an administrator account exists."""
    _require_setup_token(services, token)
    from ..camera_sources import CameraType, CameraBackend

    return services.multi_cam.test_camera_source(
        CameraType(payload.type), payload.source, CameraBackend(payload.backend)
    )


@wizard_router.post("/wizard/step")
async def wizard_submit_step(
    step: int = Body(...),
    data: dict = Body(...),
    token: str = Query(""),
    services = Depends(get_services),
):
    """Submit a setup wizard step."""
    wizard = getattr(services, 'wizard', None)
    if not wizard:
        raise HTTPException(status_code=400, detail="Setup wizard not available")
    _require_setup_token(services, token)

    result = wizard.submit_step(step, data)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error"))
    return result


@wizard_router.post("/wizard/complete")
async def wizard_complete(
    request: Request,
    response: Response,
    token: str = Query(""),
    services = Depends(get_services),
):
    """Complete the setup wizard and sign the new administrator in."""
    wizard = getattr(services, 'wizard', None)
    if not wizard:
        raise HTTPException(status_code=400, detail="Setup wizard not available")
    _require_setup_token(services, token)

    result = wizard.complete()
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error"))

    user_id = result.pop("user_id", None)
    if user_id is not None:
        session_token, _ = services.security.create_session(user_id, request)
        services.security.set_session_cookie(response, session_token)
    clear_setup_token(services.paths)
    return result
