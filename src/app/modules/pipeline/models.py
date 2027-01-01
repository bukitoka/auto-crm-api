import uuid

from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.shared.models import Base, UUIDPrimaryKeyMixin


class Pipeline(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "pipelines"

    name: Mapped[str] = mapped_column(String(100), unique=True)
    position: Mapped[int]  # the lowest one is where new deals go by default


class PipelineStage(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "pipeline_stages"
    __table_args__ = (UniqueConstraint("pipeline_id", "name"),)

    pipeline_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pipelines.id", ondelete="CASCADE"), index=True
    )
    pipeline: Mapped[Pipeline] = relationship(lazy="joined")
    name: Mapped[str] = mapped_column(String(100))
    position: Mapped[int]
    probability: Mapped[int] = mapped_column(default=0)  # percent, 0-100
    is_won: Mapped[bool] = mapped_column(default=False)
    is_lost: Mapped[bool] = mapped_column(default=False)
