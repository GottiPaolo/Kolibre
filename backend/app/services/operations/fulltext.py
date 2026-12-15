from fastapi import Depends
from sqlalchemy.orm import Session

from ... import database
from .libraries import biblioteca_scrivibile
from ...services import app_settings


def set_fulltext_settings(payload: dict, library: str = Depends(biblioteca_scrivibile), db: Session = Depends(database.get_db)):
    enabled = bool(payload.get("enabled", True))
    app_settings.set_fulltext_enabled(db, library, enabled)
    return {"enabled": enabled}
