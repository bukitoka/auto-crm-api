import uuid

from fastapi import APIRouter, status

from app.modules.auth.dependencies import CurrentUser, SuperAdminUser
from app.modules.pipeline.dependencies import PipelineServiceDep
from app.modules.pipeline.schemas import (
    PipelineRead,
    PipelineWrite,
    StageCreate,
    StageOrder,
    StageRead,
    StageUpdate,
)

router = APIRouter(prefix="/pipeline", tags=["pipeline"])


@router.get("/pipelines", response_model=list[PipelineRead])
async def list_pipelines(service: PipelineServiceDep, _: CurrentUser):
    return await service.list_pipelines()


@router.post("/pipelines", response_model=PipelineRead, status_code=status.HTTP_201_CREATED)
async def create_pipeline(data: PipelineWrite, service: PipelineServiceDep, _: SuperAdminUser):
    return await service.create_pipeline(data)


@router.patch("/pipelines/{pipeline_id}", response_model=PipelineRead)
async def rename_pipeline(
    pipeline_id: uuid.UUID, data: PipelineWrite, service: PipelineServiceDep, _: SuperAdminUser
):
    return await service.rename_pipeline(pipeline_id, data)


@router.delete("/pipelines/{pipeline_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_pipeline(pipeline_id: uuid.UUID, service: PipelineServiceDep, _: SuperAdminUser):
    await service.delete_pipeline(pipeline_id)


@router.get("/stages", response_model=list[StageRead])
async def list_stages(
    service: PipelineServiceDep, _: CurrentUser, pipeline_id: uuid.UUID | None = None
):
    return await service.list_stages(pipeline_id)


@router.post("/stages", response_model=StageRead, status_code=status.HTTP_201_CREATED)
async def create_stage(data: StageCreate, service: PipelineServiceDep, _: SuperAdminUser):
    return await service.create(data)


@router.put("/stages/order", response_model=list[StageRead])
async def reorder_stages(data: StageOrder, service: PipelineServiceDep, _: SuperAdminUser):
    return await service.reorder(data)


@router.patch("/stages/{stage_id}", response_model=StageRead)
async def update_stage(
    stage_id: uuid.UUID, data: StageUpdate, service: PipelineServiceDep, _: SuperAdminUser
):
    return await service.update(stage_id, data)


@router.delete("/stages/{stage_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_stage(
    stage_id: uuid.UUID,
    service: PipelineServiceDep,
    _: SuperAdminUser,
    move_to: uuid.UUID | None = None,
):
    """Deals in the stage are moved to `move_to` first (required when there are any)."""
    await service.delete(stage_id, move_to=move_to)
