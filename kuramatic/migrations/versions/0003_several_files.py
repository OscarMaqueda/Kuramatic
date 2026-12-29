"""several files per schematic

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-29 11:00:00
"""
from alembic import op
import sqlalchemy as sa

from kuramatic import storage


revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('schematics', sa.Column('file_label', sa.String(length=60), nullable=False, server_default=''))
    op.create_table(
        'schematic_files',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('schematic_id', sa.Integer(), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('file_label', sa.String(length=60), nullable=False),
        sa.Column('file_name', sa.String(length=255), nullable=False),
        sa.Column('file_stored', sa.String(length=80), nullable=False),
        sa.Column('file_format', sa.String(length=16), nullable=False),
        sa.Column('file_size', sa.Integer(), nullable=False),
        sa.Column('file_sha256', sa.String(length=64), nullable=False),
        sa.Column('data_version', sa.Integer(), nullable=True),
        sa.Column('size_x', sa.Integer(), nullable=False),
        sa.Column('size_y', sa.Integer(), nullable=False),
        sa.Column('size_z', sa.Integer(), nullable=False),
        sa.Column('block_count', sa.Integer(), nullable=False),
        sa.Column('detected_version', sa.String(length=16), nullable=True),
        sa.Column('analysis_json', sa.Text(), nullable=False),
        sa.Column('has_preview', sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(['schematic_id'], ['schematics.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_schematic_files_schematic_id', 'schematic_files', ['schematic_id'])
    op.create_index('ix_schematic_files_file_format', 'schematic_files', ['file_format'])
    # 3D views were named after the schematic; now each one is named after its file
    for sid, stored in op.get_bind().execute(sa.text('SELECT id, file_stored FROM schematics')):
        for p in storage.previews_dir().glob(f'{sid}.*'):
            p.rename(p.with_name(stored + p.name.removeprefix(str(sid))))


def downgrade() -> None:
    op.drop_table('schematic_files')
    op.drop_column('schematics', 'file_label')
