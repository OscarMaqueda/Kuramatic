"""Database models."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from sqlalchemy import Boolean, CheckConstraint, Column, DateTime, Float, ForeignKey, Integer, String, Table, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


schematic_tags = Table(
    'schematic_tags', Base.metadata,
    Column('schematic_id', ForeignKey('schematics.id', ondelete='CASCADE'), primary_key=True),
    Column('tag_id', ForeignKey('tags.id', ondelete='CASCADE'), primary_key=True),
)


class User(Base):
    __tablename__ = 'users'

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(40, collation='NOCASE'), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    # Bumped on password change / "log out everywhere": old session cookies stop working.
    session_epoch: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    schematics: Mapped[list[Schematic]] = relationship(back_populates='owner')


class Tag(Base):
    __tablename__ = 'tags'

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(40, collation='NOCASE'), unique=True)  # SQLite does not enforce the 40


class StoredFile:
    """A schematic file and what we found inside it. Every schematic is one (its main file) and can
    have more (SchematicFile): the variants of the same build."""
    file_label: Mapped[str] = mapped_column(String(60), default='')       # the variant's name, if it was given one
    file_name: Mapped[str] = mapped_column(String(255))
    file_stored: Mapped[str] = mapped_column(String(80))
    file_format: Mapped[str] = mapped_column(String(16), index=True)
    file_size: Mapped[int] = mapped_column(Integer)
    file_sha256: Mapped[str] = mapped_column(String(64))
    # what we found inside it
    data_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    size_x: Mapped[int] = mapped_column(Integer, default=0)
    size_y: Mapped[int] = mapped_column(Integer, default=0)
    size_z: Mapped[int] = mapped_column(Integer, default=0)
    block_count: Mapped[int] = mapped_column(Integer, default=0)
    detected_version: Mapped[str | None] = mapped_column(String(16), nullable=True)
    analysis_json: Mapped[str] = mapped_column(Text, default='{}')
    has_preview: Mapped[bool] = mapped_column(Boolean, default=False)

    @property
    def analysis(self) -> dict:
        try:
            return json.loads(self.analysis_json or '{}')
        except ValueError:
            return {}

    @property
    def file_title(self) -> str:
        return self.file_label or self.file_name.rpartition('.')[0] or self.file_name

    @property
    def file_key(self) -> str:
        """Which file a link is about (?file=...): it stays the same when the files are reordered."""
        return self.file_sha256[:8]


FILE_COLUMNS = tuple(StoredFile.__annotations__)


class Schematic(StoredFile, Base):
    __tablename__ = 'schematics'

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    slug: Mapped[str] = mapped_column(String(140))
    description: Mapped[str] = mapped_column(Text, default='')
    author: Mapped[str] = mapped_column(String(120), default='')
    source_url: Mapped[str] = mapped_column(String(500), default='')
    video_url: Mapped[str] = mapped_column(String(500), default='')
    version_min: Mapped[str | None] = mapped_column(String(16), nullable=True)
    version_max: Mapped[str | None] = mapped_column(String(16), nullable=True)
    version_min_key: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    version_max_key: Mapped[int | None] = mapped_column(Integer, nullable=True)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    # set by services.apply_fields(): downloads and ratings also change the row, and they are not edits
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    downloads: Mapped[int] = mapped_column(Integer, default=0)
    # kept up to date by services.rate(): sorting by rating needs them in the row
    rating_avg: Mapped[float | None] = mapped_column(Float, nullable=True, index=True)
    rating_count: Mapped[int] = mapped_column(Integer, default=0)
    search_text: Mapped[str] = mapped_column(Text, default='')

    owner: Mapped[User | None] = relationship(back_populates='schematics')
    photos: Mapped[list[Photo]] = relationship(back_populates='schematic', order_by='Photo.position',
                                               cascade='all, delete-orphan')
    extra_files: Mapped[list[SchematicFile]] = relationship(order_by='SchematicFile.position',
                                                            cascade='all, delete-orphan')
    tags: Mapped[list[Tag]] = relationship(secondary=schematic_tags, order_by='Tag.name')
    comments: Mapped[list[Comment]] = relationship(back_populates='schematic', order_by='Comment.created_at',
                                                   cascade='all, delete-orphan')

    @property
    def files(self) -> list[StoredFile]:
        """All of them, the main one first."""
        return [self, *self.extra_files]

    @property
    def cover(self) -> Photo | None:
        return self.photos[0] if self.photos else None


class SchematicFile(StoredFile, Base):
    """The files of a schematic after the main one."""
    __tablename__ = 'schematic_files'

    id: Mapped[int] = mapped_column(primary_key=True)
    schematic_id: Mapped[int] = mapped_column(ForeignKey('schematics.id', ondelete='CASCADE'), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)


class Photo(Base):
    __tablename__ = 'photos'

    id: Mapped[int] = mapped_column(primary_key=True)
    schematic_id: Mapped[int] = mapped_column(ForeignKey('schematics.id', ondelete='CASCADE'), index=True)
    stored: Mapped[str] = mapped_column(String(64))       # random id; files <stored>.webp / -thumb.webp
    width: Mapped[int] = mapped_column(Integer)
    height: Mapped[int] = mapped_column(Integer)
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    schematic: Mapped[Schematic] = relationship(back_populates='photos')


class Comment(Base):
    __tablename__ = 'comments'

    id: Mapped[int] = mapped_column(primary_key=True)
    schematic_id: Mapped[int] = mapped_column(ForeignKey('schematics.id', ondelete='CASCADE'), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    # replies nest without limit; deleting a comment that has replies only blanks it (the thread stays)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey('comments.id', ondelete='CASCADE'), nullable=True, index=True)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False)
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    schematic: Mapped[Schematic] = relationship(back_populates='comments')
    user: Mapped[User | None] = relationship()


class Rating(Base):
    """One rating (1-5 stars) per user and schematic; rating again replaces it."""
    __tablename__ = 'ratings'
    __table_args__ = (CheckConstraint('stars BETWEEN 1 AND 5', name='ck_ratings_stars'),)

    schematic_id: Mapped[int] = mapped_column(ForeignKey('schematics.id', ondelete='CASCADE'), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    stars: Mapped[int] = mapped_column(Integer)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class Favorite(Base):
    """The schematics each account keeps at hand; only that account sees them."""
    __tablename__ = 'favorites'

    user_id: Mapped[int] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    schematic_id: Mapped[int] = mapped_column(ForeignKey('schematics.id', ondelete='CASCADE'), primary_key=True)
