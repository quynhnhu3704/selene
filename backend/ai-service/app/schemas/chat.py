from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from app.schemas.context import RetrievedItem


class GuestSearchItem(BaseModel):
    keyword: str = Field(default="", max_length=200)
    filters: dict[str, Any] = Field(default_factory=dict)


class GuestContext(BaseModel):
    wishlist_ids: list[str] = Field(default_factory=list, max_length=30)
    wishlist_names: list[str] = Field(default_factory=list, max_length=30)
    recent_searches: list[GuestSearchItem] = Field(default_factory=list, max_length=20)


class ChatHistoryItem(BaseModel):
    role: Literal["user", "bot", "assistant"]
    text: str = Field(..., min_length=1, max_length=4000)


class ChatImageItem(BaseModel):
    data: str = Field(..., min_length=1, description="Base64 image data (with or without data URL prefix)")
    mime_type: str = Field(default="image/jpeg", min_length=1, max_length=100)


class ChatRequest(BaseModel):
    message: str = Field(default="", max_length=2000)
    images: list[ChatImageItem] = Field(default_factory=list, max_length=4)
    history: list[ChatHistoryItem] = Field(default_factory=list, max_length=10)
    top_k: int = Field(default=5, ge=1, le=20)
    user_id: str | None = Field(default=None, description="account_id của người dùng")
    session_id: str | None = Field(default=None, description="conversation_id của phiên chat")
    guest_context: GuestContext | None = Field(
        default=None,
        description="Ngữ cảnh tạm thời từ localStorage cho khách chưa đăng nhập",
    )

    @model_validator(mode="after")
    def validate_message_or_images(self) -> "ChatRequest":
        if not self.message.strip() and not self.images:
            raise ValueError("Cần nhập nội dung tin nhắn hoặc gửi kèm ít nhất 1 hình ảnh.")
        return self


class ChatResponseData(BaseModel):
    reply: str
    rewritten_query: str
    rewritten_queries: list[str] = Field(default_factory=list)
    products: list[RetrievedItem] = Field(default_factory=list)
    source: str
    context_injected: bool = False
    quick_replies: list[str] = Field(default_factory=list)
    handoff_to_staff: bool = False
    handoff_reason: str | None = None


class ChatResponse(BaseModel):
    status: int = 200
    message: str = "Gửi tin nhắn thành công!"
    data: ChatResponseData


class EndSessionRequest(BaseModel):
    session_id: str = Field(..., min_length=1, description="conversation_id cần kết thúc và tóm tắt")
    user_id: str | None = Field(default=None, description="account_id của người dùng")
    messages: list[ChatHistoryItem] | None = Field(
        default=None,
        description="Tùy chọn: truyền danh sách tin nhắn nếu chưa đồng bộ qua chat.messages",
    )


class EndSessionResponse(BaseModel):
    status: int = 200
    message: str = "Đã đưa phiên chat vào hàng đợi tóm tắt."
