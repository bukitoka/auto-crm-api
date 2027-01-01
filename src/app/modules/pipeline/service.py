import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.access import unscoped
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.modules.deals.schemas import DealStageUpdate
from app.modules.deals.service import DealService
from app.modules.pipeline.models import Pipeline, PipelineStage
from app.modules.pipeline.repository import PipelineRepository
from app.modules.pipeline.schemas import (
    PipelineWrite,
    StageCreate,
    StageOrder,
    StageRead,
    StageUpdate,
)

DEFAULT_STAGES = [  # (name, probability %, is_won, is_lost)
    ("Qualification", 10, False, False),
    ("Proposal", 40, False, False),
    ("Negotiation", 70, False, False),
    ("Won", 100, True, False),
    ("Lost", 0, False, True),
]


class PipelineService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = PipelineRepository(session)

    async def list_pipelines(self) -> list[Pipeline]:
        return await self.repo.list_pipelines()

    async def create_pipeline(self, data: PipelineWrite) -> Pipeline:
        """A new pipeline starts with the usual stages, ready to rename."""
        pipelines = await self.repo.list_pipelines()
        _check_pipeline_name(data.name, pipelines)
        position = max((p.position for p in pipelines), default=0) + 1
        pipeline = Pipeline(name=data.name, position=position)
        self.session.add(pipeline)
        await self.session.flush()
        for index, (name, probability, is_won, is_lost) in enumerate(DEFAULT_STAGES, 1):
            self.session.add(
                PipelineStage(
                    pipeline=pipeline,
                    name=name,
                    position=index,
                    probability=probability,
                    is_won=is_won,
                    is_lost=is_lost,
                )
            )
        await self.session.commit()
        return pipeline

    async def rename_pipeline(self, pipeline_id: uuid.UUID, data: PipelineWrite) -> Pipeline:
        pipeline = await self._get_pipeline(pipeline_id)
        others = [p for p in await self.repo.list_pipelines() if p.id != pipeline.id]
        _check_pipeline_name(data.name, others)
        pipeline.name = data.name
        await self.session.commit()
        return pipeline

    async def delete_pipeline(self, pipeline_id: uuid.UUID) -> None:
        pipeline = await self._get_pipeline(pipeline_id)
        if len(await self.repo.list_pipelines()) == 1:
            raise BadRequestError("The last pipeline can't be deleted")
        stages = await self.repo.list_stages(pipeline.id)
        counts = await self.repo.deal_counts()
        if any(counts.get(stage.id) for stage in stages):
            raise ConflictError("Move or delete this pipeline's deals first")
        for stage in stages:
            await self.repo.delete(stage)
        await self.session.delete(pipeline)
        await self.session.commit()

    async def list_stages(self, pipeline_id: uuid.UUID | None = None) -> list[StageRead]:
        counts = await self.repo.deal_counts()
        return [_read(stage, counts) for stage in await self.repo.list_stages(pipeline_id)]

    async def create(self, data: StageCreate) -> StageRead:
        pipeline = (
            await self._get_pipeline(data.pipeline_id)
            if data.pipeline_id
            else (await self.repo.list_pipelines())[0]
        )
        stages = await self.repo.list_stages(pipeline.id)
        stage = PipelineStage(**data.model_dump(exclude={"pipeline_id"}), position=0)
        stage.pipeline = pipeline
        stage.pipeline_id = pipeline.id
        _validate(stage, stages)

        # Open stages are inserted before the first won/lost stage; won/lost ones go last.
        index = len(stages)
        if not _is_closed(stage):
            index = next((i for i, s in enumerate(stages) if _is_closed(s)), len(stages))
        stages.insert(index, stage)
        for position, s in enumerate(stages, 1):
            s.position = position

        await self.repo.add(stage)
        await self.session.commit()
        return _read(stage, {})

    async def update(self, stage_id: uuid.UUID, data: StageUpdate) -> StageRead:
        stage = await self._get(stage_id)
        stages = await self.repo.list_stages(stage.pipeline_id)
        was_closed = _is_closed(stage)
        for field, value in data.model_dump(exclude_unset=True).items():
            setattr(stage, field, value)
        _validate(stage, stages)
        if not was_closed and _is_closed(stage) and not _has_other_open_stage(stage, stages):
            raise BadRequestError("The pipeline needs at least one open stage")

        if _is_closed(stage) != was_closed:
            # Keep deals' closed_at in line with the stage, as moving a deal would.
            await self.repo.set_deals_closed(stage.id, closed=_is_closed(stage))
        await self.session.commit()
        return _read(stage, await self.repo.deal_counts())

    async def reorder(self, data: StageOrder) -> list[StageRead]:
        first = await self._get(data.stage_ids[0])
        stages = {s.id: s for s in await self.repo.list_stages(first.pipeline_id)}
        if len(data.stage_ids) != len(stages) or set(data.stage_ids) != set(stages):
            raise BadRequestError("The new order must list every stage exactly once")
        for position, stage_id in enumerate(data.stage_ids, 1):
            stages[stage_id].position = position
        await self.session.commit()
        return await self.list_stages(first.pipeline_id)

    async def delete(self, stage_id: uuid.UUID, *, move_to: uuid.UUID | None) -> None:
        """Delete a stage; its deals (if any) are first moved to `move_to`."""
        stage = await self._get(stage_id)
        if not _is_closed(stage) and not _has_other_open_stage(
            stage, await self.repo.list_stages(stage.pipeline_id)
        ):
            raise BadRequestError("The last open stage can't be deleted")

        deal_ids = await self.repo.deal_ids_in_stage(stage.id)
        if deal_ids:
            if move_to is None:
                raise ConflictError(
                    f"This stage has {len(deal_ids)} deal(s). Choose a stage to move them to."
                )
            if move_to == stage.id:
                raise BadRequestError("Deals can't be moved to the stage being deleted")
            await self._get(move_to)
            # One by one through DealService so closed_at and stage events behave as usual.
            deals = DealService(self.session)
            with unscoped(self.session):
                for deal_id in deal_ids:
                    await deals.change_stage(deal_id, DealStageUpdate(stage_id=move_to))

        await self.repo.delete(stage)
        await self.session.commit()

    async def _get_pipeline(self, pipeline_id: uuid.UUID) -> Pipeline:
        pipeline = await self.repo.get_pipeline(pipeline_id)
        if pipeline is None:
            raise NotFoundError("Pipeline not found")
        return pipeline

    async def _get(self, stage_id: uuid.UUID) -> PipelineStage:
        stage = await self.repo.get_stage(stage_id)
        if stage is None:
            raise NotFoundError("Pipeline stage not found")
        return stage


def _check_pipeline_name(name: str, others: list[Pipeline]) -> None:
    if any(p.name.casefold() == name.casefold() for p in others):
        raise ConflictError(f"A pipeline named '{name}' already exists")


def _is_closed(stage: PipelineStage) -> bool:
    return stage.is_won or stage.is_lost


def _has_other_open_stage(stage: PipelineStage, stages: list[PipelineStage]) -> bool:
    return any(s is not stage and not _is_closed(s) for s in stages)


def _validate(stage: PipelineStage, stages: list[PipelineStage]) -> None:
    if stage.is_won and stage.is_lost:
        raise BadRequestError("A stage can't be both won and lost")
    name = stage.name.casefold()
    if any(s is not stage and s.name.casefold() == name for s in stages):
        raise ConflictError(f"A stage named '{stage.name}' already exists")


def _read(stage: PipelineStage, counts: dict[uuid.UUID, int]) -> StageRead:
    return StageRead.model_validate(stage).model_copy(
        update={"deal_count": counts.get(stage.id, 0), "pipeline_name": stage.pipeline.name}
    )
