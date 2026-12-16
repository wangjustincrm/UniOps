""""Which questions have I marked?" — answered from the Marked list, in code.

Asked "你可以查询到我mark问题有哪些吗？" three times, the planner chose the task
inbox each time and the reply was 406 open tasks (ISS-0102). The marked
questions are a list this service keeps (api/v1/assistant_saved.py, PRD
AST-007), so the question is recognised in code (assistant_words) and answered from that list,
whatever tool the planner picked. The questions are the person's own words and
are quoted as saved, never passed through a model.
"""
from __future__ import annotations

from sqlalchemy import select

from app.models.assistant_saved_question import AssistantSavedQuestion


async def my_marked(db, user_id) -> list[str]:
    """The person's marked questions, newest first — the Marked list's order
    (assistant_saved._list)."""
    rows = (await db.execute(
        select(AssistantSavedQuestion.question)
        .where(AssistantSavedQuestion.user_id == user_id)
        .order_by(AssistantSavedQuestion.created_at.desc())
    )).scalars().all()
    return list(rows)
