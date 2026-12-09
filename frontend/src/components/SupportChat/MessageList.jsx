import Avatar from "./Avatar";
import botAvatar from "../../assets/images/default-chatbot.png";
import EmptyState from "../common/EmptyState";
import Loading from "../common/Loading";
import ProductImage from "../common/ProductImage";
import { Fragment, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import {
  ReactionPicker,
  ReactionBadge,
  ReactionDetailModal,
} from "./MessageReaction";
import { formatChatTime } from "../../utils/chatTime";
import { productGroups } from "../Chatbot/styling";

function stripQuickRepliesTag(text) {
  return String(text || "")
    .replace(/<<QUICK_REPLIES>>[\s\S]*?(?:<<\/QUICK_REPLIES>>|$)/gi, "")
    .trim();
}

function stripMarkdown(text) {
  return stripQuickRepliesTag(text)
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/\*([^*\n]+)\*/g, "$1")
    .replace(/`([^`\n]+)`/g, "$1")
    .replace(/\s+/g, " ")
    .trim();
}

function renderInlineMarkdown(text) {
  if (!text) return null;
  const parts = String(text).split(/(\*\*[^*]+\*\*|`[^`\n]+`)/g);
  return parts.map((part, idx) => {
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      return <strong key={idx}>{part.slice(2, -2)}</strong>;
    }
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
      return (
        <code key={idx} className="support-msg-code">
          {part.slice(1, -1)}
        </code>
      );
    }
    return <Fragment key={idx}>{part}</Fragment>;
  });
}

function renderListItemBody(rawItem) {
  const match = String(rawItem || "").match(
    /^\s*\*\*([^*]+)\*\*\s*[:–-]\s*(.+)$/,
  );
  if (match) {
    return (
      <div className="support-msg-list-content">
        <span className="support-msg-item-title">{match[1].trim()}</span>
        <span className="support-msg-item-desc">
          {renderInlineMarkdown(match[2].trim())}
        </span>
      </div>
    );
  }
  return (
    <div className="support-msg-list-content">
      {renderInlineMarkdown(rawItem)}
    </div>
  );
}

function FormattedMessageContent({ text }) {
  const cleaned = stripQuickRepliesTag(text);
  if (!cleaned) return null;

  const lines = cleaned.split(/\r?\n/);
  const blocks = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();

    if (!trimmed) {
      i += 1;
      continue;
    }

    // Danh sách đánh số: 1. ...
    if (/^\d+\.\s+/.test(trimmed)) {
      const items = [];
      while (i < lines.length) {
        const cur = lines[i].trim();
        const m = cur.match(/^(\d+)\.\s+(.+)$/);
        if (!m) break;
        items.push({ num: m[1], text: m[2] });
        i += 1;
      }
      blocks.push({ type: "ol", items });
      continue;
    }

    // Danh sách gạch đầu dòng: - ... hoặc • ...
    if (/^[-*•]\s+/.test(trimmed)) {
      const items = [];
      while (i < lines.length) {
        const cur = lines[i].trim();
        const m = cur.match(/^[-*•]\s+(.+)$/);
        if (!m) break;
        items.push({ text: m[1] });
        i += 1;
      }
      blocks.push({ type: "ul", items });
      continue;
    }

    // Đoạn văn bản thường (gộp các dòng liên tiếp không phải list)
    const paraLines = [];
    while (i < lines.length) {
      const cur = lines[i].trim();
      if (!cur || /^\d+\.\s+/.test(cur) || /^[-*•]\s+/.test(cur)) break;
      paraLines.push(lines[i]);
      i += 1;
    }
    blocks.push({ type: "p", lines: paraLines });
  }

  return (
    <div className="support-msg-rich">
      {blocks.map((block, bIdx) => {
        if (block.type === "ol") {
          return (
            <ol key={bIdx} className="support-msg-list support-msg-list-ordered">
              {block.items.map((item, idx) => (
                <li key={idx} className="support-msg-list-item">
                  <span className="support-msg-list-num">{item.num}</span>
                  {renderListItemBody(item.text)}
                </li>
              ))}
            </ol>
          );
        }

        if (block.type === "ul") {
          return (
            <ul key={bIdx} className="support-msg-list support-msg-list-bullet">
              {block.items.map((item, idx) => (
                <li key={idx} className="support-msg-list-item">
                  <span className="support-msg-list-dot" aria-hidden="true" />
                  {renderListItemBody(item.text)}
                </li>
              ))}
            </ul>
          );
        }

        return (
          <p key={bIdx} className="support-msg-paragraph">
            {block.lines.map((paraLine, lIdx) => (
              <Fragment key={lIdx}>
                {lIdx > 0 && <br />}
                {renderInlineMarkdown(paraLine)}
              </Fragment>
            ))}
          </p>
        );
      })}
    </div>
  );
}

function AttachmentImage({ src, name, className, style }) {
  const [failedUrl, setFailedUrl] = useState(null);
  if (!src || failedUrl === src) {
    return (
      <span
        className="support-image-unavailable"
        role="img"
        aria-label={`Không tải được ảnh ${name || "đính kèm"}`}
      >
        <i className="bi bi-image" />
        <span>Ảnh không khả dụng</span>
      </span>
    );
  }
  return (
    <img
      src={src}
      alt={name || "Hình ảnh đính kèm"}
      className={className}
      style={style}
      loading="lazy"
      onError={() => setFailedUrl(src)}
    />
  );
}

// Định dạng kích thước tệp tin (KB, MB)
function formatFileSize(bytes) {
  if (!bytes || isNaN(bytes)) return "";
  const num = Number(bytes);
  if (num < 1024) return `${num} B`;
  if (num < 1024 * 1024) return `${(num / 1024).toFixed(1)} KB`;
  return `${(num / (1024 * 1024)).toFixed(1)} MB`;
}

const IMAGE_ATTACHMENT_EXTS = new Set([
  "jpg",
  "jpeg",
  "png",
  "gif",
  "webp",
  "svg",
  "bmp",
  "heic",
  "avif",
]);

function isImageAttachment(att) {
  if (!att) return false;
  const attType = (att.file_type || "").toLowerCase();
  if (attType.startsWith("image/")) return true;
  const nameOrUrl = att.file_name || att.file_url || "";
  const ext = nameOrUrl.split(".").pop()?.split("?")[0]?.toLowerCase() || "";
  return IMAGE_ATTACHMENT_EXTS.has(ext);
}

// Trích xuất và chuẩn hóa thông tin media từ tin nhắn
function resolveMedia(message) {
  let fileUrl = message.file_url || null;
  let fileName = message.file_name || null;
  let fileSize = message.file_size || null;
  let fileType = message.file_type || null;
  let messageType = message.message_type || "text";
  let caption = message.content || "";

  let attachmentsList = Array.isArray(message.attachments)
    ? message.attachments
    : [];

  // Nếu tin nhắn có danh sách attachments từ bảng message_attachments
  if (attachmentsList.length > 0) {
    const firstAtt = attachmentsList[0];
    fileUrl = fileUrl || firstAtt.file_url;
    fileName = fileName || firstAtt.file_name;
    fileSize = fileSize || firstAtt.file_size;
    fileType = fileType || firstAtt.file_type;
  }

  // Dự phòng: Nếu content là JSON fallback
  if (typeof caption === "string" && caption.startsWith("{")) {
    try {
      const parsed = JSON.parse(caption);
      if (parsed.file_url || parsed.url) {
        fileUrl = parsed.file_url || parsed.url;
        fileName = parsed.file_name || parsed.name || fileName;
        fileSize = parsed.file_size || parsed.size || fileSize;
        fileType = parsed.file_type || parsed.type || fileType;
        if (parsed.type) messageType = parsed.type;
        caption = parsed.text || parsed.caption || "";
      }
    } catch {
      // Giữ nguyên caption
    }
  }

  // Nếu content là URL trực tiếp
  if (!fileUrl && typeof caption === "string" && caption.startsWith("http")) {
    fileUrl = caption;
  }

  // Tự động phân loại nếu có link file
  if (fileUrl) {
    const ext = (fileName || fileUrl)
      .split(".")
      .pop()
      ?.split("?")[0]
      ?.toLowerCase();
    const mime = (fileType || "").toLowerCase();

    if (
      messageType === "image" ||
      mime.startsWith("image/") ||
      [
        "jpg",
        "jpeg",
        "png",
        "gif",
        "webp",
        "svg",
        "bmp",
        "heic",
        "avif",
      ].includes(ext)
    ) {
      messageType = "image";
    } else if (
      messageType === "video" ||
      mime.startsWith("video/") ||
      ["mp4", "webm", "mov", "mkv", "avi"].includes(ext)
    ) {
      messageType = "video";
    } else if (
      messageType === "audio" ||
      mime.startsWith("audio/") ||
      ["mp3", "wav", "ogg", "m4a"].includes(ext)
    ) {
      messageType = "audio";
    } else if (messageType !== "image" && messageType !== "video") {
      messageType = "file";
    }
  }

  // Ẩn lời nhắn phụ nếu nó chỉ là tên file trùng lặp hoặc chuỗi placeholder
  const isCaptionRedundant =
    caption === fileName ||
    caption === fileUrl ||
    caption === "[Hình ảnh]" ||
    caption === "[Video]" ||
    caption === "[Tệp đính kèm]" ||
    /^\[\d+\s+(hình ảnh|video|ghi âm|tệp đính kèm)\]$/i.test(caption.trim());

  const displayCaption = isCaptionRedundant ? "" : caption;

  return {
    fileUrl,
    fileName,
    fileSize,
    fileType,
    messageType,
    displayCaption,
    attachmentsList,
  };
}

export default function MessageList({
  messages,
  accountId,
  isCustomer = false,
  customerName = "Khách hàng",
  hasMore,
  loadingMore,
  onLoadMore,
  onJumpToMessage,
  onReply,
  onReact,
  onRemoveReaction,
  showAvatars = false,
  staffAvatar,
  customerAvatar,
}) {
  const [activePickerMessageId, setActivePickerMessageId] = useState(null);
  const [detailModalMessageId, setDetailModalMessageId] = useState(null);
  const bottomRef = useRef(null);
  const containerRef = useRef(null);
  const isAtBottomRef = useRef(true);
  const lastId = messages.at(-1)?.message_id;

  const handleScroll = () => {
    const el = containerRef.current;
    if (!el) return;
    const distanceToBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    isAtBottomRef.current = distanceToBottom <= 80;
  };

  useEffect(() => {
    if (isAtBottomRef.current) {
      bottomRef.current?.scrollIntoView({ block: "nearest" });
    }
  }, [lastId]);

  // Cuộn mượt đến tin nhắn gốc khi bấm vào trích dẫn reply
  const scrollToMessage = (targetMessageId, targetMessage = null) => {
    if (!targetMessageId) return;
    isAtBottomRef.current = false;
    const element = document.getElementById(`msg-${targetMessageId}`);
    if (element) {
      element.scrollIntoView({ behavior: "smooth", block: "center" });
      const bubble =
        element.querySelector(".support-bubble") ||
        element.querySelector(".support-external-media") ||
        element.querySelector(".support-external-media-grid");
      if (bubble) {
        bubble.classList.add("support-bubble-highlight");
        setTimeout(() => {
          bubble.classList.remove("support-bubble-highlight");
        }, 1800);
      }
      return;
    }

    // Nếu tin nhắn nằm ở phần cũ hơn chưa tải vào danh sách
    if (onJumpToMessage) {
      onJumpToMessage(targetMessageId, targetMessage);
    }
  };

  const getReplySenderName = (replyObj) => {
    if (!replyObj) return "Tin nhắn";
    const isReplySenderCustomer =
      replyObj.sender_role === "customer" ||
      replyObj.sender_type === "customer";

    if (isCustomer) {
      if (
        isReplySenderCustomer ||
        (accountId && String(replyObj.sender_id) === String(accountId))
      ) {
        return "Bạn";
      }
      if (replyObj.sender_type === "ai") return "Selene AI";
      return "Nhân viên hỗ trợ";
    } else {
      if (isReplySenderCustomer) {
        return customerName || "Khách hàng";
      }
      if (replyObj.sender_type === "ai") return "Selene AI";
      if (accountId && String(replyObj.sender_id) === String(accountId)) {
        return "Bạn";
      }
      return "Nhân viên hỗ trợ";
    }
  };

  const extractReplyProduct = (replyObj, parentMsg = null) => {
    const raw =
      replyObj?.reply_product ||
      replyObj?._replyProduct ||
      parentMsg?.reply_product ||
      null;
    if (!raw || typeof raw !== "object") return null;
    const productId = String(raw.product_id || raw.id || "").trim();
    const productName = String(raw.product_name || raw.name || "").trim();
    if (!productId && !productName) return null;
    const imageUrl =
      raw.image_url ||
      (Array.isArray(raw.image_urls) ? raw.image_urls[0] : raw.image_urls) ||
      raw.payload?.image_url ||
      null;
    const currentPrice = Number(raw.discount_price ?? raw.original_price ?? 0);
    const originalPrice = Number(raw.original_price ?? 0);
    return {
      product_id: productId,
      product_name: productName,
      image_url: imageUrl,
      currentPrice: Number.isFinite(currentPrice) && currentPrice > 0 ? currentPrice : 0,
      originalPrice: Number.isFinite(originalPrice) && originalPrice > 0 ? originalPrice : 0,
      hasDiscount: originalPrice > currentPrice && currentPrice > 0,
    };
  };

  const getReplyText = (replyObj) => {
    if (!replyObj) return "";
    const replyProduct = extractReplyProduct(replyObj);
    if (replyProduct) {
      return replyProduct.currentPrice > 0
        ? `${replyProduct.product_name} (${replyProduct.currentPrice.toLocaleString("vi-VN")} đ)`
        : replyProduct.product_name;
    }
    if (replyObj.message_type === "image") {
      return replyObj.content && replyObj.content !== "[Hình ảnh]"
        ? `[Hình ảnh] ${replyObj.content}`
        : "[Hình ảnh]";
    }
    if (replyObj.message_type === "video") {
      return replyObj.content && replyObj.content !== "[Video]"
        ? `[Video] ${replyObj.content}`
        : "[Video]";
    }
    if (replyObj.message_type === "audio") return "[Âm thanh]";
    if (replyObj.attachments && replyObj.attachments.length > 0) {
      return `[Tệp đính kèm] ${replyObj.attachments[0].file_name || ""}`;
    }
    return stripMarkdown(replyObj.content) || "Tin nhắn";
  };

  return (
    <div
      ref={containerRef}
      onScroll={handleScroll}
      className="support-messages"
      role="log"
      aria-label="Tin nhắn hỗ trợ"
      aria-live="polite"
    >
      {loadingMore ? (
        <Loading text="Đang tải tin nhắn..." />
      ) : (
        hasMore && (
          <button
            type="button"
            className="btn btn-sm btn-light d-block mx-auto mb-3"
            disabled={loadingMore}
            onClick={onLoadMore}
          >
            <i className="bi bi-clock-history me-1" />
            Xem tin nhắn cũ hơn
          </button>
        )
      )}
      {!messages.length && (
        <div className="support-empty">
          <EmptyState text="Không có tin nhắn nào để hiển thị" />
        </div>
      )}
      {messages.map((message) => {
        const isAiMessage = message.sender_type === "ai";
        const isSenderCustomer =
          message.sender_role === "customer" && !isAiMessage;
        const own = isCustomer
          ? isSenderCustomer ||
            (!isAiMessage &&
              String(message.sender_id) === String(accountId))
          : !isSenderCustomer &&
            (String(message.sender_id) === String(accountId) ||
              message.sender_role === "staff" ||
              message.sender_role === "admin" ||
              isAiMessage);
        const groups = productGroups(message);
        const hasStyledProducts = groups.some((g) => g.products?.length > 0);

        const {
          fileUrl,
          fileName,
          fileSize,
          messageType,
          displayCaption,
          attachmentsList,
        } = resolveMedia(message);

        const isSingleImage = Boolean(
          fileUrl &&
            messageType === "image" &&
            (!attachmentsList || attachmentsList.length <= 1),
        );
        const multiImageAttachments =
          attachmentsList && attachmentsList.length > 1
            ? attachmentsList.filter(isImageAttachment)
            : [];
        const nonImageAttachments =
          attachmentsList && attachmentsList.length > 1
            ? attachmentsList.filter((att) => !isImageAttachment(att))
            : [];
        const externalImages = isSingleImage
          ? [
              {
                file_url: fileUrl,
                file_name: fileName || "Hình ảnh đính kèm",
              },
            ]
          : multiImageAttachments;
        const isPureExternalImages =
          isSingleImage ||
          (attachmentsList &&
            attachmentsList.length > 1 &&
            externalImages.length > 0 &&
            nonImageAttachments.length === 0);
        const showBubbleBody =
          !isPureExternalImages ||
          Boolean(displayCaption) ||
          Boolean(message.reply_to);

        const hasReactions =
          Boolean(message.reaction_summary?.total > 0) ||
          Boolean(
            Array.isArray(message.reactions) && message.reactions.length > 0,
          );

        const myReaction = Array.isArray(message.reactions)
          ? message.reactions.find(
              (r) => String(r.account_id) === String(accountId),
            )
          : null;
        const myReactionEmoji = myReaction?.reaction || null;

        // Nút hành động hiển thị khi rê chuột vào tin nhắn (Reaction + Reply)
        const actionButtons = (
          <div className="support-msg-actions">
            {/* Nút thả biểu cảm (Reaction) */}
            <button
              type="button"
              className={`support-msg-action-btn support-react-btn${
                activePickerMessageId === message.message_id ? " active" : ""
              }`}
              title="Bày tỏ cảm xúc"
              onClick={(e) => {
                e.stopPropagation();
                setActivePickerMessageId((prev) =>
                  prev === message.message_id ? null : message.message_id,
                );
              }}
            >
              <svg
                width="15"
                height="15"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
              >
                <circle cx="12" cy="12" r="10" />
                <path d="M8 14s1.5 2 4 2 4-2 4-2" />
                <line x1="9" y1="9" x2="9.01" y2="9" />
                <line x1="15" y1="9" x2="15.01" y2="9" />
              </svg>
            </button>

            {/* Nút trả lời tin nhắn (Reply) */}
            <button
              type="button"
              className="support-msg-action-btn reply-btn"
              title="Trả lời tin nhắn"
              onClick={() => onReply && onReply(message)}
            >
              <svg width="14" height="14" viewBox="0 0 24 24" fill="#0084ff">
                <path d="M14.017 21v-7.391c0-5.704 3.731-9.57 8.983-10.609l.995 2.151c-2.432.917-3.995 3.638-3.995 5.849h4v10h-9.983zm-14.017 0v-7.391c0-5.704 3.748-9.57 9-10.609l.996 2.151c-2.433.917-3.996 3.638-3.996 5.849h3.983v10h-9.983z" />
              </svg>
            </button>
          </div>
        );

        return (
          <div
            id={`msg-${message.message_id}`}
            key={message.message_id}
            className={`support-message-row${own ? " own" : ""}${
              hasReactions ? " support-has-reactions" : ""
            }`}
          >
            {/* Nếu là tin nhắn của chính mình: nút hành động xuất hiện bên trái */}
            {showAvatars && !own && (
              <span className="support-message-avatar" aria-hidden="true">
                <Avatar src={message.sender_avatar_url || customerAvatar} />
              </span>
            )}
            {own && actionButtons}

            <div
              className={`support-message-body${own ? " own" : ""}${
                !showBubbleBody ? " media-only" : ""
              }`}
            >
              {/* Thanh chọn biểu cảm nổi bên trên tin nhắn (Capsule pill theo mẫu) */}
              {activePickerMessageId === message.message_id && (
                <ReactionPicker
                  currentReaction={myReactionEmoji}
                  onSelectReaction={(emoji) => {
                    setActivePickerMessageId(null);
                    onReact?.(message.message_id, emoji);
                  }}
                  onRemoveReaction={() => {
                    setActivePickerMessageId(null);
                    if (onRemoveReaction) {
                      onRemoveReaction(message.message_id);
                    } else if (onReact && myReactionEmoji) {
                      onReact(message.message_id, myReactionEmoji);
                    }
                  }}
                  onClose={() => setActivePickerMessageId(null)}
                />
              )}

              {/* Hình ảnh hiển thị độc lập bên ngoài khung bong bóng (1 ảnh hoặc nhiều ảnh) */}
              {externalImages.length === 1 && (
                <div className="support-external-media">
                  <a
                    href={externalImages[0].file_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    title={`Xem ảnh: ${externalImages[0].file_name || "Hình ảnh đính kèm"}`}
                  >
                    <AttachmentImage
                      src={externalImages[0].file_url}
                      name={externalImages[0].file_name}
                      className="support-external-img"
                    />
                  </a>
                </div>
              )}
              {externalImages.length > 1 && (
                <div
                  className={`support-external-media-grid${
                    externalImages.length === 2 ? " count-2" : ""
                  }`}
                >
                  {externalImages.map((att, idx) => (
                    <div
                      key={att.attachment_id || idx}
                      className="support-external-media-item"
                    >
                      <a
                        href={att.file_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        title={`Xem ảnh: ${att.file_name || "Hình ảnh đính kèm"}`}
                      >
                        <AttachmentImage
                          src={att.file_url}
                          name={att.file_name}
                          className="support-external-grid-img"
                        />
                      </a>
                    </div>
                  ))}
                </div>
              )}

              {showBubbleBody ? (
                <div
                  className={`support-bubble${isAiMessage ? " is-ai" : ""}${
                    hasReactions ? " support-has-reactions" : ""
                  }`}
                >
                  {isAiMessage && !isCustomer && (
                    <div className="support-ai-header">
                      <span className="support-ai-badge">
                        <i className="bi bi-stars" aria-hidden="true" />
                        Selene AI
                      </span>
                    </div>
                  )}
                  {/* Hiển thị trích dẫn tin nhắn gốc nếu đây là tin nhắn reply */}
                  {message.reply_to &&
                    (() => {
                      const quotedProduct = extractReplyProduct(
                        message.reply_to,
                        message,
                      );
                      return (
                        <div
                          className={`support-reply-quote${quotedProduct ? " is-product" : ""}`}
                          onClick={() =>
                            scrollToMessage(
                              message.reply_to.message_id,
                              message.reply_to,
                            )
                          }
                          title="Nhấp để cuộn đến tin nhắn được trả lời"
                        >
                          <div className="support-reply-quote-sender">
                            <svg
                              width="11"
                              height="11"
                              viewBox="0 0 24 24"
                              fill="currentColor"
                              className="me-1"
                            >
                              <path d="M14.017 21v-7.391c0-5.704 3.731-9.57 8.983-10.609l.995 2.151c-2.432.917-3.995 3.638-3.995 5.849h4v10h-9.983zm-14.017 0v-7.391c0-5.704 3.748-9.57 9-10.609l.996 2.151c-2.433.917-3.996 3.638-3.996 5.849h3.983v10h-9.983z" />
                            </svg>
                            <span>
                              {quotedProduct
                                ? `${getReplySenderName(message.reply_to)} · Sản phẩm`
                                : getReplySenderName(message.reply_to)}
                            </span>
                          </div>
                          {quotedProduct ? (
                            <div className="support-reply-product">
                              <div className="support-reply-product-thumb">
                                <ProductImage
                                  src={quotedProduct.image_url}
                                  alt={quotedProduct.product_name}
                                />
                              </div>
                              <div className="support-reply-product-info">
                                <div className="support-reply-product-name">
                                  {quotedProduct.product_name}
                                </div>
                                {quotedProduct.currentPrice > 0 && (
                                  <div className="support-reply-product-price-row">
                                    <span className="support-reply-product-price">
                                      {quotedProduct.currentPrice.toLocaleString("vi-VN")}{" "}
                                      đ
                                    </span>
                                    {quotedProduct.hasDiscount && (
                                      <span className="support-reply-product-original">
                                        {quotedProduct.originalPrice.toLocaleString("vi-VN")}{" "}
                                        đ
                                      </span>
                                    )}
                                  </div>
                                )}
                              </div>
                              {quotedProduct.product_id && (
                                <Link
                                  to={`/san-pham/${encodeURIComponent(quotedProduct.product_id)}`}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="support-reply-product-link"
                                  title="Xem chi tiết sản phẩm"
                                  onClick={(e) => e.stopPropagation()}
                                >
                                  <i className="bi bi-box-arrow-up-right" />
                                </Link>
                              )}
                            </div>
                          ) : (
                            <div className="support-reply-quote-text">
                              {getReplyText(message.reply_to)}
                            </div>
                          )}
                        </div>
                      );
                    })()}

                  {/* Hiển thị các tệp tin không phải ảnh khi tin nhắn có nhiều attachments (ảnh đã tách lên trên) */}
                  {attachmentsList &&
                  attachmentsList.length > 1 &&
                  nonImageAttachments.length > 0 ? (
                    <div className="support-multi-attachments">
                      <div
                        className="support-attachments-grid"
                        style={{
                          display: "flex",
                          flexWrap: "wrap",
                          gap: "6px",
                          maxWidth: "420px",
                          marginTop: "2px",
                          marginBottom: "4px",
                        }}
                      >
                        {nonImageAttachments.map((att, idx) => {
                          const attUrl = att.file_url;
                          const attName = att.file_name || "file";
                          const attType = (att.file_type || "").toLowerCase();
                          const ext = (
                            attName.split(".").pop() || ""
                          ).toLowerCase();
                          const isVid =
                            attType.startsWith("video/") ||
                            ["mp4", "mov", "webm", "mkv", "avi"].includes(ext);
                          const isAud =
                            attType.startsWith("audio/") ||
                            ["mp3", "wav", "ogg", "m4a"].includes(ext);

                          if (isVid) {
                            return (
                              <div
                                key={att.attachment_id || idx}
                                style={{
                                  width: "100%",
                                  maxWidth: "340px",
                                  marginBottom: "4px",
                                }}
                              >
                                <video
                                  controls
                                  src={attUrl}
                                  style={{
                                    width: "100%",
                                    borderRadius: "8px",
                                    maxHeight: "200px",
                                  }}
                                  preload="metadata"
                                />
                              </div>
                            );
                          }

                          if (isAud) {
                            return (
                              <div
                                key={att.attachment_id || idx}
                                style={{
                                  width: "100%",
                                  maxWidth: "300px",
                                  marginBottom: "4px",
                                }}
                              >
                                <audio
                                  controls
                                  src={attUrl}
                                  style={{ width: "100%" }}
                                />
                              </div>
                            );
                          }

                          return (
                            <div
                              key={att.attachment_id || idx}
                              className="support-file-box"
                              style={{ width: "100%", marginBottom: "4px" }}
                            >
                              <a
                                href={attUrl}
                                target="_blank"
                                rel="noopener noreferrer"
                                download={attName || true}
                                className="support-file-link"
                                title="Bấm để tải về"
                              >
                                <div className="support-file-icon">
                                  <i className="bi bi-file-earmark-arrow-down-fill" />
                                </div>
                                <div className="support-file-meta">
                                  <div
                                    className="support-file-title"
                                    title={attName}
                                  >
                                    {attName}
                                  </div>
                                  {att.file_size && (
                                    <div className="support-file-size">
                                      {formatFileSize(att.file_size)}
                                    </div>
                                  )}
                                </div>
                                <i className="bi bi-download support-file-dl-icon" />
                              </a>
                            </div>
                          );
                        })}
                      </div>
                      {displayCaption && (
                        <div className="support-media-caption mt-1">
                          <FormattedMessageContent text={displayCaption} />
                        </div>
                      )}
                    </div>
                  ) : (
                    <>
                      {/* 1. Nếu là tin nhắn ảnh kèm văn bản: ảnh đã hiển thị bên ngoài, khung bong bóng chỉ chứa văn bản */}
                      {isPureExternalImages && displayCaption && (
                        <FormattedMessageContent text={displayCaption} />
                      )}

                      {/* 2. Tin nhắn Video */}
                      {fileUrl && messageType === "video" && (
                        <div className="support-media-box">
                          <video
                            controls
                            src={fileUrl}
                            className="support-video-preview"
                            preload="metadata"
                          >
                            Trình duyệt không hỗ trợ phát video này.
                          </video>
                          {displayCaption && (
                            <div className="support-media-caption">
                              <FormattedMessageContent text={displayCaption} />
                            </div>
                          )}
                        </div>
                      )}

                      {/* 3. Tin nhắn Âm thanh / Ghi âm */}
                      {fileUrl && messageType === "audio" && (
                        <div className="support-media-box">
                          <audio
                            controls
                            src={fileUrl}
                            className="support-audio-preview"
                          />
                          {displayCaption && (
                            <div className="support-media-caption">
                              <FormattedMessageContent text={displayCaption} />
                            </div>
                          )}
                        </div>
                      )}

                      {/* 4. Tin nhắn Tệp tin / Tài liệu đính kèm */}
                      {fileUrl && messageType === "file" && (
                        <div className="support-file-box">
                          <a
                            href={fileUrl}
                            target="_blank"
                            rel="noopener noreferrer"
                            download={fileName || true}
                            className="support-file-link"
                            title="Bấm để tải về"
                          >
                            <div className="support-file-icon">
                              <i className="bi bi-file-earmark-arrow-down-fill" />
                            </div>
                            <div className="support-file-meta">
                              <div
                                className="support-file-title"
                                title={fileName || "Tệp tin đính kèm"}
                              >
                                {fileName || "Tệp tin đính kèm"}
                              </div>
                              {fileSize && (
                                <div className="support-file-size">
                                  {formatFileSize(fileSize)}
                                </div>
                              )}
                            </div>
                            <i className="bi bi-download support-file-dl-icon" />
                          </a>
                          {displayCaption && (
                            <div className="support-media-caption mt-1">
                              <FormattedMessageContent text={displayCaption} />
                            </div>
                          )}
                        </div>
                      )}

                      {/* 5. Tin nhắn văn bản thuần túy */}
                      {!fileUrl &&
                        (!attachmentsList || attachmentsList.length === 0) && (
                          <FormattedMessageContent text={message.content} />
                        )}
                    </>
                  )}

                  {hasStyledProducts && (
                    <div className="support-ai-products">
                      {groups.map((group, gIdx) => (
                        <div
                          key={group.outfit?.outfit_id || `group-${gIdx}`}
                          className="support-ai-product-group"
                        >
                          {group.outfit && (
                            <div className="support-ai-outfit-head">
                              <strong>
                                Bộ {gIdx + 1}: {group.outfit.title}
                              </strong>
                              {Number.isFinite(group.outfit.total_price) && (
                                <span className="support-ai-outfit-total">
                                  {Number(
                                    group.outfit.total_price,
                                  ).toLocaleString("vi-VN")}{" "}
                                  đ
                                </span>
                              )}
                            </div>
                          )}
                          <div className="support-ai-product-list">
                            {group.products.map((product, pIdx) => {
                              const productId = product.product_id || product.id;
                              const price = Number(
                                product.discount_price ??
                                  product.original_price ??
                                  0,
                              );
                              return (
                                <Link
                                  key={String(productId || pIdx)}
                                  to={`/san-pham/${encodeURIComponent(productId)}`}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="support-ai-product-card"
                                >
                                  <div className="support-ai-product-thumb">
                                    <ProductImage
                                      src={
                                        product.image_url ||
                                        product.image_urls ||
                                        product.payload?.image_url
                                      }
                                      alt={product.product_name || ""}
                                    />
                                  </div>
                                  <div className="support-ai-product-info">
                                    <div className="support-ai-product-name">
                                      {product.product_name}
                                    </div>
                                    {price > 0 && (
                                      <div className="support-ai-product-price">
                                        {price.toLocaleString("vi-VN")} đ
                                      </div>
                                    )}
                                  </div>
                                  <i
                                    className="bi bi-box-arrow-up-right support-ai-product-ext"
                                    aria-hidden="true"
                                  />
                                </Link>
                              );
                            })}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}

                  <small>
                    {formatChatTime(message.created_at) || "Vừa xong"}
                    {own && (
                      <span className="ms-2">
                        {message.is_read ? "Đã xem" : "Đã gửi"}
                      </span>
                    )}
                  </small>

                  {/* Huy hiệu tổng hợp cảm xúc gắn ở chân tin nhắn (như trong ảnh mẫu) */}
                  {hasReactions && (
                    <ReactionBadge
                      messageId={message.message_id}
                      reactions={message.reactions}
                      summary={message.reaction_summary}
                      currentAccountId={accountId}
                      own={own}
                      onClick={() => setDetailModalMessageId(message.message_id)}
                    />
                  )}
                </div>
              ) : (
                <div className={`support-external-footer${own ? " own" : ""}`}>
                  <small className="support-external-time">
                    {formatChatTime(message.created_at) || "Vừa xong"}
                    {own && (
                      <span className="ms-2">
                        {message.is_read ? "Đã xem" : "Đã gửi"}
                      </span>
                    )}
                  </small>
                  {hasReactions && (
                    <ReactionBadge
                      messageId={message.message_id}
                      reactions={message.reactions}
                      summary={message.reaction_summary}
                      currentAccountId={accountId}
                      own={own}
                      onClick={() => setDetailModalMessageId(message.message_id)}
                    />
                  )}
                </div>
              )}
            </div>

            {/* Nếu là tin nhắn của đối phương: nút hành động xuất hiện bên phải */}
            {!own && actionButtons}
            {showAvatars && own && (
              <span className="support-message-avatar" aria-hidden="true">
                <Avatar src={message.sender_type === "ai"
                  ? botAvatar
                  : message.sender_avatar_url || (String(message.sender_id) === String(accountId) ? staffAvatar : null)} />
              </span>
            )}
          </div>
        );
      })}

      {/* Modal chi tiết danh sách người thả cảm xúc */}
      {detailModalMessageId && (
        <ReactionDetailModal
          messageId={detailModalMessageId}
          isOpen={Boolean(detailModalMessageId)}
          onClose={() => setDetailModalMessageId(null)}
          currentAccountId={accountId}
          onRemoveMyReaction={(msgId) => {
            if (onRemoveReaction) {
              onRemoveReaction(msgId);
            } else if (onReact) {
              const targetMsg = messages.find(
                (m) => String(m.message_id) === String(msgId),
              );
              const myR = targetMsg?.reactions?.find(
                (r) => String(r.account_id) === String(accountId),
              );
              if (myR) onReact(msgId, myR.reaction);
            }
          }}
        />
      )}
      <div ref={bottomRef} />
    </div>
  );
}
