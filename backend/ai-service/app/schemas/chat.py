from typing import Any, Literal
import base64
import binascii

from pydantic import BaseModel, Field, model_validator

from app.schemas.context import RetrievedItem
from app.schemas.styling import Outfit, StylingState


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

    @model_validator(mode='after')
    def validate_image(self):
        raw = self.data.strip()
        mime = self.mime_type.lower()
        if raw.startswith('data:'):
            header, sep, raw = raw.partition(';base64,')
            if not sep or header[5:].lower() != mime:
                raise ValueError('Invalid image data URL / MIME')
        if mime not in ('image/jpeg','image/png','image/webp','image/gif') or len(raw) > 7_000_000:
            raise ValueError('Unsupported image MIME or image exceeds 5 MB')
        try:
            decoded = base64.b64decode(raw, validate=True)
        except (ValueError, binascii.Error):
            raise ValueError('Invalid base64 image') from None
        signatures = {'image/jpeg': decoded.startswith(b'\xff\xd8\xff'),
            'image/png': decoded.startswith(b'\x89PNG\r\n\x1a\n'),
            'image/gif': decoded.startswith((b'GIF87a', b'GIF89a')),
            'image/webp': decoded.startswith(b'RIFF') and decoded[8:12] == b'WEBP'}
        if len(decoded) > 5 * 1024 * 1024 or not signatures[mime]:
            raise ValueError('Image content does not match MIME or exceeds 5 MB')
        self.data = raw
        return self


class ChatRequest(BaseModel):
    anchor_product_id: str | None = Field(default=None, max_length=100)
    styling_state: StylingState | None = None
    message: str = Field(default="", max_length=2000)
    images: list[ChatImageItem] = Field(default_factory=list, max_length=4)
    history: list[ChatHistoryItem] = Field(default_factory=list, max_length=30)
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
    outfits: list[Outfit] = Field(default_factory=list)
    styling_state: StylingState | None = None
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
