"""favorites

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-29 12:30:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'favorites',
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('schematic_id', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(['schematic_id'], ['schematics.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('user_id', 'schematic_id'),
    )


def downgrade() -> None:
    op.drop_table('favorites')
