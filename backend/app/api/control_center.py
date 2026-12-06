from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from ..db.models import (
    AgentProfileSaveRequest,
    AppStoreInstallRequest,
    ToolActionRequest,
    ToolSelectRequest,
    WorkflowNodeApprovalRequest,
    WorkflowPlanRequest,
)
from ..services.hardware import detect_hardware
from ..services.master_orchestrator import MasterOrchestratorService
from ..services.tool_registry import ToolRegistryService

router = APIRouter(prefix="/api/control-center", tags=["control-center"])


@router.get("/hardware")
def get_hardware_report(refresh: bool = Query(default=False)) -> dict:
    return detect_hardware(force_refresh=refresh)


@router.get("/tools")
def list_tools(refresh: bool = Query(default=False)) -> dict:
    return ToolRegistryService().probe_all_tools(refresh=refresh)


@router.post("/tools/select")
def select_tools(req: ToolSelectRequest) -> dict:
    try:
        return ToolRegistryService().select_tools_for_requirements(req)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/tools/{tool_id}/action")
def tool_action(tool_id: str, req: ToolActionRequest) -> dict:
    try:
        return ToolRegistryService().execute_tool_action(tool_id, req.action, explicit_confirm=req.explicit_confirm)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/models")
def get_ai_models(refresh_cloud: bool = Query(default=False)) -> dict:
    return ToolRegistryService().get_ai_models_catalog(refresh_cloud=refresh_cloud)


@router.get("/codecs")
def get_codecs(refresh: bool = Query(default=False)) -> dict:
    return ToolRegistryService().get_codecs_catalog(refresh=refresh)


@router.post("/install/start")
def start_appstore_install(req: AppStoreInstallRequest) -> dict:
    try:
        return ToolRegistryService().start_install_task(
            kind=req.kind,
            target_id=req.target_id,
            action=req.action,
            explicit_confirm=req.explicit_confirm,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/install/tasks")
def list_appstore_install_tasks() -> dict:
    return {"tasks": ToolRegistryService().list_install_tasks()}


@router.get("/install/tasks/{task_id}")
def get_appstore_install_task(task_id: str) -> dict:
    try:
        return {"task": ToolRegistryService().get_install_task(task_id)}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/install/tasks/{task_id}/cancel")
def cancel_appstore_install_task(task_id: str) -> dict:
    try:
        return {"task": ToolRegistryService().cancel_install_task(task_id)}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/agents")
def list_agents() -> dict:
    return {"agents": MasterOrchestratorService().list_specialist_agents()}


@router.get("/profiles")
def list_profiles() -> dict:
    return {"profiles": MasterOrchestratorService().list_profiles()}


@router.post("/profiles")
def save_profile(req: AgentProfileSaveRequest) -> dict:
    try:
        return {"profile": MasterOrchestratorService().save_profile(req)}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/profiles/{profile_id}")
def delete_profile(profile_id: str) -> dict:
    try:
        MasterOrchestratorService().delete_profile(profile_id)
        return {"deleted": profile_id}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/workflows")
def list_workflows(limit: int = Query(default=40, ge=1, le=200)) -> dict:
    return {"workflows": MasterOrchestratorService().list_workflows(limit=limit)}


@router.get("/workflows/{workflow_id}")
def get_workflow(workflow_id: str) -> dict:
    try:
        return {"workflow": MasterOrchestratorService().get_workflow(workflow_id)}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/workflows/plan")
def create_workflow_plan(req: WorkflowPlanRequest) -> dict:
    try:
        return {"workflow": MasterOrchestratorService().create_workflow_plan(req)}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/workflows/{workflow_id}/start")
def start_workflow(workflow_id: str) -> dict:
    try:
        return {"workflow": MasterOrchestratorService().start_workflow(workflow_id)}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/workflows/{workflow_id}/pause")
def pause_workflow(workflow_id: str) -> dict:
    try:
        return {"workflow": MasterOrchestratorService().pause_workflow(workflow_id)}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/workflows/{workflow_id}/resume")
def resume_workflow(workflow_id: str) -> dict:
    try:
        return {"workflow": MasterOrchestratorService().resume_workflow(workflow_id)}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/workflows/{workflow_id}/cancel")
def cancel_workflow(workflow_id: str) -> dict:
    try:
        return {"workflow": MasterOrchestratorService().cancel_workflow(workflow_id)}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/workflows/{workflow_id}/approve")
def approve_workflow(workflow_id: str, req: WorkflowNodeApprovalRequest) -> dict:
    try:
        return {"workflow": MasterOrchestratorService().approve_workflow_and_continue(workflow_id, req)}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/workflows/{workflow_id}/nodes/{node_id}/retry")
def retry_workflow_node(workflow_id: str, node_id: str) -> dict:
    try:
        return {"workflow": MasterOrchestratorService().retry_workflow_node(workflow_id, node_id)}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
