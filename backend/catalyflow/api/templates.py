from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from catalyflow.config import get_settings
from catalyflow.db.session import get_session
from catalyflow.templates import load_templates, resolved_spec

router = APIRouter(prefix="/templates", tags=["templates"])
Session = Annotated[AsyncSession, Depends(get_session)]


class TemplateOut(BaseModel):
    key: str
    name: str
    description: str
    spec: dict[str, Any]


@router.get("")
async def list_templates(session: Session) -> list[TemplateOut]:
    """內建範本；知識庫積木會指向範本匯入時建立的知識庫。"""
    return [
        TemplateOut(
            key=t.key,
            name=t.name,
            description=t.description,
            spec=await resolved_spec(session, t),
        )
        for t in load_templates(get_settings().templates_dir)
    ]
