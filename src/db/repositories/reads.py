"""Reads: one product seen by one scan."""

from src.db.models import Read
from src.db.repositories.base import BaseRepository


class ReadRepository(BaseRepository[Read]):
    _model = Read
