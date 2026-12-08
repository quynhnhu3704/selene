import { useRef, useState, useEffect } from "react";

export default function MessageInput({
  disabled,
  onSend,
  replyingTo = null,
  onCancelReply,
  customerName = "",
  isCustomer = false,
}) {
  const [content, setContent] = useState("");
  const [files, setFiles] = useState([]);
  const [filePreviews, setFilePreviews] = useState([]);
  const filePreviewsRef = useRef([]);
  const fileInputRef = useRef(null);
  const imageInputRef = useRef(null);
  const [showEmojiPicker, setShowEmojiPicker] = useState(false);
  const textareaRef = useRef(null);

  useEffect(() => {
    filePreviewsRef.current = filePreviews;
  }, [filePreviews]);

  useEffect(() => {
    return () => {
      filePreviewsRef.current.forEach((item) => {
        if (item.previewUrl) URL.revokeObjectURL(item.previewUrl);
      });
    };
  }, []);

  // Tự động focus vào textarea khi người dùng bấm reply
  useEffect(() => {
    if (replyingTo) {
      textareaRef.current?.focus();
    }
  }, [replyingTo]);

  const appendFiles = (rawFiles) => {
    if (!rawFiles?.length) return;

    const valid = [];
    for (const selected of rawFiles) {
      if (selected.size > 50 * 1024 * 1024) {
        alert(`Tệp "${selected.name}" vượt quá dung lượng tối đa 50MB!`);
      } else {
        valid.push(selected);
      }
    }

    if (valid.length === 0) return;

    const remainingSlots = Math.max(0, 30 - filePreviewsRef.current.length);
    const accepted = valid.slice(0, remainingSlots);
    if (accepted.length === 0) return;

    const newPreviews = accepted.map((file) => {
      const isImg = file.type?.startsWith("image/");
      return {
        file,
        previewUrl: isImg ? URL.createObjectURL(file) : null,
        name: file.name,
        size: file.size,
        type: file.type || "",
        isImage: isImg,
      };
    });

    setFiles((prev) => [...prev, ...accepted]);
    setFilePreviews((prev) => [...prev, ...newPreviews]);
  };

  const handleFileChange = (e) => {
    const selectedList = Array.from(e.target.files || []);
    if (selectedList.length > 0) {
      appendFiles(selectedList);
      e.target.value = "";
      if (fileInputRef.current) fileInputRef.current.value = "";
      if (imageInputRef.current) imageInputRef.current.value = "";
    }
  };

  // Dán ảnh/tệp trực tiếp từ clipboard (Ctrl+V) vào khung nhập liệu
  const handlePaste = (e) => {
    if (disabled) return;
    const clipboardData = e.clipboardData;
    if (!clipboardData) return;

    const pastedFiles = [];
    const items = Array.from(clipboardData.items || []);
    items.forEach((item, idx) => {
      if (item.kind === "file") {
        const file = item.getAsFile();
        if (file) {
          const ext = file.type?.split("/")[1] || "png";
          const namedFile =
            file.name && file.name !== "image.png"
              ? file
              : new File([file], `pasted-image-${Date.now()}-${idx}.${ext}`, {
                  type: file.type || "image/png",
                });
          pastedFiles.push(namedFile);
        }
      }
    });

    if (pastedFiles.length === 0 && clipboardData.files?.length) {
      pastedFiles.push(...Array.from(clipboardData.files));
    }

    if (pastedFiles.length > 0) {
      if (!clipboardData.getData("text/plain")) {
        e.preventDefault();
      }
      appendFiles(pastedFiles);
    }
  };

  const removeFile = (index) => {
    setFilePreviews((prev) => {
      const target = prev[index];
      if (target?.previewUrl) {
        URL.revokeObjectURL(target.previewUrl);
      }
      return prev.filter((_, i) => i !== index);
    });
    setFiles((prev) => prev.filter((_, i) => i !== index));
    if (fileInputRef.current) fileInputRef.current.value = "";
    if (imageInputRef.current) imageInputRef.current.value = "";
  };

  const clearFiles = () => {
    filePreviewsRef.current.forEach((item) => {
      if (item.previewUrl) URL.revokeObjectURL(item.previewUrl);
    });
    setFilePreviews([]);
    setFiles([]);
    if (fileInputRef.current) fileInputRef.current.value = "";
    if (imageInputRef.current) imageInputRef.current.value = "";
  };

  // Trích xuất text xem trước của tin nhắn đang được reply
  const getReplyPreview = (msg) => {
    if (!msg) return "";
    if (msg.message_type === "image") {
      return msg.content && msg.content !== "[Hình ảnh]"
        ? `[Hình ảnh] ${msg.content}`
        : "[Hình ảnh]";
    }
    if (msg.message_type === "video") {
      return msg.content && msg.content !== "[Video]"
        ? `[Video] ${msg.content}`
        : "[Video]";
    }
    if (msg.message_type === "audio") return "[Âm thanh]";
    if (msg.attachments && msg.attachments.length > 0) {
      return `[Tệp đính kèm] ${msg.attachments[0].file_name || ""}`;
    }
    return msg.content || "Tin nhắn";
  };

  const submit = (event) => {
    if (event) event.preventDefault();
    if (disabled || (!content.trim() && files.length === 0)) return;

    const payload = {
      content: content.trim(),
      files: [...files],
      file: files.length > 0 ? files[0] : null,
      reply_to_message_id: replyingTo?.message_id || null,
      client_id: crypto.randomUUID(),
    };

    setContent("");
    clearFiles();
    if (onCancelReply) onCancelReply();

    Promise.resolve(onSend?.(payload)).catch(() => {
      // Lỗi đã được xử lý và thông báo bởi onSend
    });
  };

  // Xác định placeholder: Admin hiển thị gợi ý tag tên khách hàng, Khách hàng hiển thị placeholder thân thiện
  const inputPlaceholder = disabled
    ? "Chưa thể gửi tin nhắn"
    : files.length > 0
      ? files.length === 1
        ? `Đã chọn "${files[0].name}" (nhập chú thích nếu muốn)...`
        : `Đã chọn ${files.length} tệp tin (nhập chú thích nếu muốn)...`
      : replyingTo
        ? `Trả lời tin nhắn...`
        : !isCustomer && customerName
          ? `Nhập @, tin nhắn tới ${customerName}`
          : "Nhập tin nhắn của bạn...";

  return (
    <div className="support-composer-wrapper">
      {/* 1. Thanh hiển thị tin nhắn đang được Reply (như hình mẫu) */}
      {replyingTo && (
        <div className="support-reply-banner">
          <div className="support-reply-banner-body">
            <div className="support-reply-banner-title gap-2">
              <svg
                width="13"
                height="13"
                viewBox="0 0 24 24"
                fill="#0084ff"
                className="flex-shrink-0"
                style={{ display: "inline-block", verticalAlign: "-2px" }}
              >
                <path d="M14.017 21v-7.391c0-5.704 3.731-9.57 8.983-10.609l.995 2.151c-2.432.917-3.995 3.638-3.995 5.849h4v10h-9.983zm-14.017 0v-7.391c0-5.704 3.748-9.57 9-10.609l.996 2.151c-2.433.917-3.996 3.638-3.996 5.849h3.983v10h-9.983z" />
              </svg>
              <span>Trả lời</span>
            </div>
            <div
              className="support-reply-banner-text"
              title={getReplyPreview(replyingTo)}
            >
              {getReplyPreview(replyingTo)}
            </div>
          </div>
          <button
            type="button"
            className="support-reply-banner-close"
            onClick={onCancelReply}
            title="Hủy trả lời"
          >
            <i className="bi bi-x-lg" />
          </button>
        </div>
      )}

      {/* 2. Thanh xem trước danh sách tệp đính kèm (hiển thị ảnh thu nhỏ như bên client) */}
      {filePreviews.length > 0 && (
        <div
          className="support-file-preview-bar"
          style={{
            display: "flex",
            flexWrap: "wrap",
            gap: "8px",
            alignItems: "center",
            maxHeight: "130px",
            overflowY: "auto",
            padding: "8px 12px",
            backgroundColor: "#f8f9fa",
            borderBottom: "1px solid #e9ecef",
          }}
        >
          {filePreviews.map((p, idx) =>
            p.previewUrl ? (
              <div
                key={idx}
                style={{
                  position: "relative",
                  display: "inline-flex",
                  alignItems: "center",
                  justifyContent: "center",
                  borderRadius: "8px",
                  border: "1px solid #dee2e6",
                  background: "#ffffff",
                }}
              >
                <img
                  src={p.previewUrl}
                  alt={p.name || "Preview"}
                  title={p.name}
                  style={{
                    width: "48px",
                    height: "48px",
                    objectFit: "cover",
                    borderRadius: "8px",
                    display: "block",
                  }}
                />
                <button
                  type="button"
                  onClick={() => removeFile(idx)}
                  style={{
                    position: "absolute",
                    top: "-6px",
                    right: "-6px",
                    background: "#ffffff",
                    border: "none",
                    borderRadius: "50%",
                    color: "#dc3545",
                    cursor: "pointer",
                    padding: 0,
                    lineHeight: 1,
                    fontSize: "15px",
                  }}
                  title="Xóa ảnh này"
                >
                  <i className="bi bi-x-circle-fill" />
                </button>
              </div>
            ) : (
              <div
                key={idx}
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: "6px",
                  background: "#ffffff",
                  border: "1px solid #dee2e6",
                  borderRadius: "6px",
                  padding: "4px 8px",
                  fontSize: "12px",
                  maxWidth: "220px",
                }}
              >
                <i
                  className={
                    p.type.startsWith("video/")
                      ? "bi bi-film text-danger"
                      : "bi bi-file-earmark text-primary"
                  }
                  style={{ fontSize: "15px" }}
                />
                <span
                  style={{
                    maxWidth: "120px",
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                    whiteSpace: "nowrap",
                  }}
                  title={p.name}
                >
                  {p.name}
                </span>
                <span className="text-muted" style={{ fontSize: "10px" }}>
                  ({(p.size / 1024).toFixed(0)} KB)
                </span>
                <button
                  type="button"
                  onClick={() => removeFile(idx)}
                  style={{
                    border: "none",
                    background: "transparent",
                    color: "#dc3545",
                    padding: 0,
                    cursor: "pointer",
                    display: "flex",
                    lineHeight: 1,
                  }}
                  title="Xóa tệp này"
                >
                  <i className="bi bi-x-circle-fill" />
                </button>
              </div>
            ),
          )}
          {filePreviews.length > 1 && (
            <button
              type="button"
              onClick={clearFiles}
              className="btn btn-link btn-sm text-muted p-0 ms-auto"
              style={{ fontSize: "11px", textDecoration: "none" }}
            >
              Xóa tất cả ({filePreviews.length})
            </button>
          )}
        </div>
      )}

      {/* 3. Form nhập liệu tin nhắn */}
      <form className="support-composer" onSubmit={submit}>
        {!isCustomer && (
          <>
            <input
              type="file"
              ref={imageInputRef}
              multiple
              accept="image/*"
              hidden
              onChange={handleFileChange}
              disabled={disabled}
            />
            <button
              type="button"
              className="form-btn btn btn-retry btn-outline-dark mb-0"
              title="Đính kèm hình ảnh"
              aria-label="Đính kèm hình ảnh"
              disabled={disabled}
              onClick={() => imageInputRef.current?.click()}
            >
              <i className="bi bi-image" />
            </button>
          </>
        )}
        <input
          type="file"
          ref={fileInputRef}
          multiple
          style={{ display: "none" }}
          onChange={handleFileChange}
          accept="image/*,video/*,.pdf,.doc,.docx,.xls,.xlsx,.txt,.zip,.rar"
          disabled={disabled}
        />
        <button
          type="button"
          className={
            isCustomer
              ? "support-composer-btn"
              : "form-btn btn btn-retry btn-outline-dark mb-0"
          }
          onClick={() => fileInputRef.current?.click()}
          disabled={disabled}
          title="Đính kèm hình ảnh, video hoặc tệp tin (hỗ trợ chọn nhiều tệp)"
        >
          <i className="bi bi-paperclip" />
        </button>

        {!isCustomer && (
          <div className="support-emoji-control">
            <button
              type="button"
              className="form-btn btn btn-retry btn-outline-dark mb-0"
              title="Chèn biểu tượng cảm xúc"
              aria-label="Chèn biểu tượng cảm xúc"
              aria-expanded={showEmojiPicker}
              disabled={disabled}
              onClick={() => setShowEmojiPicker((value) => !value)}
            >
              <i className="bi bi-emoji-smile" />
            </button>
            {showEmojiPicker && (
              <div
                className="support-emoji-picker"
                role="group"
                aria-label="Biểu tượng cảm xúc"
              >
                {["😊", "❤️", "👍", "😍", "🙏", "🎉", "👋", "✨"].map(
                  (emoji) => (
                    <button
                      type="button"
                      key={emoji}
                      aria-label={emoji}
                      onClick={() => {
                        setContent((value) => (value + emoji).slice(0, 2000));
                        setShowEmojiPicker(false);
                        textareaRef.current?.focus();
                      }}
                    >
                      {emoji}
                    </button>
                  ),
                )}
              </div>
            )}
          </div>
        )}

        <textarea
          ref={textareaRef}
          aria-label="Nội dung tin nhắn"
          placeholder={inputPlaceholder}
          rows={isCustomer ? 2 : 1}
          maxLength={2000}
          value={content}
          disabled={disabled}
          onChange={(event) => setContent(event.target.value)}
          onPaste={handlePaste}
          onKeyDown={(event) => {
            if (event.key === "Escape" && replyingTo) {
              onCancelReply?.();
            } else if (
              event.key === "Enter" &&
              !event.shiftKey &&
              !event.nativeEvent.isComposing
            ) {
              submit(event);
            }
          }}
        />

        <button
          className={
            isCustomer ? "btn btn-dark" : "form-btn btn btn-dark mb-0"
          }
          type="submit"
          disabled={disabled || (!content.trim() && files.length === 0)}
          aria-label="Gửi tin nhắn"
          title="Gửi tin nhắn (Enter)"
        >
          <i className="bi bi-send" />
        </button>
      </form>
    </div>
  );
}
