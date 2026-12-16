"""HTTP edge of the Chat box (step 16): POST /chat and GET /chat/questions. Same paths, function names, request body,
response bodies and status codes as before; the logic is in app/boxes/chat (taken from the Container). Not part of any box."""
from fastapi import APIRouter, HTTPException, Request

from app.api.operational_response_models import ChatAnswerResponse, ChatQuestionsResponse
from app.boxes.chat.api import ChatAPI, ChatIn, ChatInvalid, ChatScopeRequired, ChatUnavailable


def create_router(chat_api: ChatAPI):
    router = APIRouter(prefix="/chat", tags=["Chat"])

    @router.get("/questions", summary="Suggested questions for the widget", response_model=ChatQuestionsResponse)
    def questions(request: Request):
        return chat_api.suggested_questions(getattr(request.state, "authorization", None))

    @router.post("", summary="Ask the building a question", response_model=ChatAnswerResponse)
    def chat(body: ChatIn, request: Request):
        try:
            return chat_api.answer(body, authorization=getattr(request.state, "authorization", None),
                                   scoped_systems=getattr(request.state, "rbac_systems", None))
        except ChatInvalid as exc:
            raise HTTPException(400, exc.message)
        except ChatScopeRequired as exc:
            raise HTTPException(403, detail={"code": exc.code, "message": exc.message})
        except ChatUnavailable as exc:
            raise HTTPException(503, exc.message)

    return router
