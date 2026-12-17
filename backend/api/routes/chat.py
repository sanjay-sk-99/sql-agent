"""POST /api/chat -- the SSE endpoint. DELETE /api/chat/{session_id} -- reset.

Mirrors ask.py's run_chat() exactly, just over HTTP instead of in-process:
same turn-recording rule, same history rendering, same graph entrypoint.
"""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from api import sessions
from api.serialization import _serialize_result, _sse
from sqlagent.agent.graph import astream_ask
from sqlagent.llm import Turn, render_history

router = APIRouter()


class ChatRequest(BaseModel):
    session_id: str
    question: str
    provider: str | None = None


async def _stream(session_id: str, question: str, provider: str | None):
    turns = sessions.get_turns(session_id)
    final_state: dict = {}

    async for mode, payload in astream_ask(question, provider, render_history(turns)):
        if mode == "updates":
            for node_output in payload.values():
                for ev in node_output.get("trace", []):
                    yield _sse({"type": "trace", "step": ev["step"], "detail": ev["detail"]})
        elif mode == "values":
            final_state = payload

    result = final_state.get("result")
    explanation = final_state.get("explanation")
    yield _sse({
        "type": "done",
        "sql": final_state.get("sql"),
        "explanation": explanation,
        "answer_note": final_state.get("answer_note"),
        "attempts": final_state.get("attempts", 0),
        "result": _serialize_result(result),
    })

    if result is not None and result.ok and explanation:
        turns.append(Turn(question, final_state.get("sql") or "", explanation))


@router.post("/api/chat")
async def chat(req: ChatRequest):
    return StreamingResponse(
        _stream(req.session_id, req.question, req.provider),
        media_type="text/event-stream",
    )


@router.delete("/api/chat/{session_id}")
async def reset(session_id: str):
    sessions.clear(session_id)
    return {"ok": True}
