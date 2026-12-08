import { useState, useEffect } from "react";
import MessageList from "./MessageList";
import MessageInput from "./MessageInput";
import Loading from "../common/Loading";

export default function ChatPanel({
  conversation,
  customerName = "Khách hàng",
  user,
  messages = [],
  loading = false,
  error = null,
  pagination = null,
  loadingMore = false,
  onLoadMore,
  onJumpToMessage,
  onSend,
  onAssign,
  assigning = false,
  onClose,
  closing = false,
  onReopen,
  reopening = false,
  canShowMessages = false,
  canSendMessage = false,
  isPending = false,
  isProcessing = false,
  isClosed = false,
  isAssignedToMe = false,
  onReact,
  onRemoveReaction,
}) {
  const [replyingTo, setReplyingTo] = useState(null);

  // Tự động hủy trạng thái reply khi chuyển sang cuộc hội thoại khác
  useEffect(() => {
    setReplyingTo(null);
  }, [conversation?.conversation_id]);

  const currentAccountId = user?.accountId || user?.account_id || user?.id || 1;
  const isCustomer = user?.role === "customer";

  const showMessages = isCustomer ? true : canShowMessages;
  const showSendInput = isCustomer ? true : canSendMessage;
  const checkPending = isCustomer ? false : isPending;
  const checkProcessing = isCustomer ? false : isProcessing;
  const checkAssignedToMe = isCustomer ? true : isAssignedToMe;

  // 1. Trạng thái đang tải tin nhắn (chỉ hiện màn hình chờ khi chưa có tin nhắn nào)
  if (loading && (!messages || messages.length === 0)) {
    return (
      <div className="support-chat-panel">
        <div className="support-empty py-5">
          <Loading text="Đang tải tin nhắn..." />
        </div>
      </div>
    );
  }

  // 2. Trạng thái lỗi khi tải tin nhắn
  if (error) {
    return (
      <div className="support-chat-panel">
        <div className="support-empty py-5">
          <i className="bi bi-exclamation-triangle text-danger" />
          <h5>Không thể tải tin nhắn</h5>
          <p className="text-danger">{error}</p>
        </div>
      </div>
    );
  }

  // 3. Trạng thái Processing nhưng không phải nhân viên đang đăng nhập: Không hiển thị tin nhắn và thanh gửi
  if (checkProcessing && !checkAssignedToMe) {
    return (
      <div className="support-chat-panel">
        <div className="support-state-notice">
          <div className="support-state-icon locked">
            <i className="bi bi-shield-lock" />
          </div>
          <h5>Đang được xử lý bởi nhân viên khác</h5>
          <p>
            Bạn không phải là nhân viên tiếp nhận cuộc trò chuyện này nên không
            thể xem nội dung tin nhắn và thông tin khách hàng.
          </p>
        </div>
      </div>
    );
  }

  // 4. Hiển thị tin nhắn:
  // - Nếu processing & là nhân viên đang đăng nhập: Hiển thị tin nhắn + thanh gửi tin nhắn
  // - Nếu pending: Hiển thị tin nhắn thôi, thanh gửi bị ẩn, có thanh thông báo & nút nhận xử lý ở dưới
  // - Nếu closed: Hiển thị tin nhắn thôi, thanh gửi bị ẩn, có thông báo cuộc trò chuyện đã kết thúc
  if (showMessages) {
    return (
      <div className="support-chat-panel">
        <MessageList
          messages={messages}
          accountId={currentAccountId}
          isCustomer={isCustomer}
          showAvatars={!isCustomer}
          staffAvatar={user?.avatar_url}
          customerAvatar={conversation?.customer?.avatar_url || conversation?.customer_avatar_url}
          customerName={customerName}
          hasMore={pagination?.has_more}
          loadingMore={loadingMore}
          onLoadMore={onLoadMore}
          onJumpToMessage={onJumpToMessage}
          onReply={(msg) => setReplyingTo(msg)}
          onReact={onReact}
          onRemoveReaction={onRemoveReaction}
        />

        {isClosed && (
          <div className="support-notice d-flex align-items-center justify-content-between py-2 px-3 flex-wrap gap-2">
            <span>
              <i className="bi bi-info-circle text-secondary me-2" />
              {isCustomer
                ? "Cuộc trò chuyện đã kết thúc. Bạn có thể mở lại để tiếp tục hỗ trợ."
                : "Cuộc trò chuyện đã kết thúc."}
            </span>
            {isCustomer && onReopen && (
              <button
                type="button"
                className="btn btn-outline-dark btn-sm d-inline-flex align-items-center gap-1"
                onClick={onReopen}
                disabled={reopening}
              >
                {reopening ? (
                  <span
                    className="spinner-border spinner-border-sm me-1"
                    role="status"
                  />
                ) : (
                  <i className="bi bi-arrow-counterclockwise" />
                )}
                <span>{reopening ? "Đang mở lại..." : "Mở lại hội thoại"}</span>
              </button>
            )}
          </div>
        )}

        {checkPending && (
          <div className="support-notice d-flex align-items-center py-2 px-3 flex-wrap gap-2">
            <span>
              <i className="bi bi-clock-history text-warning me-2" />
              Cuộc trò chuyện đang chờ hỗ trợ. Vui lòng nhận xử lý để trả lời
              khách hàng.
            </span>
          </div>
        )}

        {showSendInput && (!isClosed || isCustomer) && !checkPending && (
          <MessageInput
            disabled={false}
            onSend={onSend}
            replyingTo={replyingTo}
            onCancelReply={() => setReplyingTo(null)}
            customerName={customerName}
            isCustomer={isCustomer}
          />
        )}
      </div>
    );
  }

  // Fallback mặc định
  return (
    <div className="support-chat-panel">
      <div className="support-empty py-5">
        <i className="bi bi-chat-square-text" />
        <h5>Chưa thể hiển thị tin nhắn</h5>
        <p>
          Vui lòng kiểm tra lại quyền truy cập hoặc trạng thái cuộc hội thoại.
        </p>
      </div>
    </div>
  );
}
