import { ConversationService } from "../services/conversation.service.js";
import { MessageService } from "../services/message.service.js";
import { notifyConversation } from "../socket.js";

const parseJsonField = (raw) => {
  if (!raw) return null;
  if (typeof raw === "object") return raw;
  if (typeof raw === "string") {
    try {
      return JSON.parse(raw);
    } catch {
      return null;
    }
  }
  return null;
};

// Lấy danh sách các cuộc trò chuyện
export const getConversations = async (req, res, next) => {
  try {
    const { status, search, order } = req.query;
    const user = req.user;

    const result = await ConversationService.getConversations(user, {
      status,
      search,
      order,
    });

    return res.status(200).json({
      success: true,
      message: "Lấy danh sách cuộc trò chuyện thành công!",
      data: result.conversations,
      summary: result.summary,
    });
  } catch (error) {
    next(error);
  }
};

// Lấy danh sách 10 tin nhắn mới nhất kèm thông tin khách hàng và đơn hàng 2 tháng gần đây theo ID cuộc hội thoại (conversation_id)
export const getConversationDetails = async (req, res, next) => {
  try {
    // ID ở URL là conversation_id (ID cuộc hội thoại được chọn) hoặc customer_id
    const conversationId = req.params.conversationId || req.params.id;
    const { before, limit } = req.query;
    const user = req.user;

    const result = await ConversationService.getConversationDetails(
      user,
      conversationId,
      {
        before,
        limit: limit ? Number(limit) : 10,
      },
    );

    return res.status(200).json({
      success: true,
      message: "Lấy thông tin cuộc trò chuyện và tin nhắn thành công!",
      data: {
        conversation_id: result.conversation.conversation_id, // ID cuộc hội thoại
        customer_id: result.conversation.customer_id, // ID khách hàng
        customer_name:
          result.customer?.full_name || result.conversation.customer_name,
        assigned_staff_id:
          result.assigned_staff_id ||
          result.conversation.assigned_staff_id ||
          null,
        status: result.conversation.status,
        customer: {
          account_id:
            result.customer?.account_id || result.conversation.customer_id,
          profile_id: result.customer?.profile_id || null,
          full_name:
            result.customer?.full_name ||
            result.conversation.customer_name ||
            "Khách hàng",
          email: result.customer?.email || "Chưa có email",
          phone_number:
            result.customer?.phone_number || "Chưa có số điện thoại",
          avatar_url: result.customer?.avatar_url || null,
        },
        orders: result.orders, // 3 đơn hàng gần đây nhất (trong 2 tháng)
        messages: result.messages, // Danh sách 10 tin nhắn mới nhất
        pagination: result.pagination,
      },
    });
  } catch (error) {
    next(error);
  }
};

// Lấy danh sách tin nhắn theo từng khách hàng (mỗi lần 10 tin nhắn gần nhất, khi kéo lên thì lấy thêm)
export const getCustomerMessages = async (req, res, next) => {
  try {
    const customerId = req.params.customerId;
    const { before, limit } = req.query;
    const user = req.user;

    const result = await ConversationService.getCustomerMessages(
      user,
      customerId,
      {
        before,
        limit: limit ? Number(limit) : 10,
      },
    );

    return res.status(200).json({
      success: true,
      message: "Lấy danh sách tin nhắn theo khách hàng thành công!",
      data: {
        conversation_id: result.conversation.conversation_id,
        customer_id: result.customer?.account_id || customerId,
        customer_name:
          result.customer?.full_name || result.conversation.customer_name,
        assigned_staff_id: result.assigned_staff_id || null,
        status: result.conversation.status,
        customer: {
          account_id: result.customer?.account_id || customerId,
          profile_id: result.customer?.profile_id || null,
          full_name:
            result.customer?.full_name ||
            result.conversation.customer_name ||
            "Khách hàng",
          email: result.customer?.email || "Chưa có email",
          phone_number:
            result.customer?.phone_number || "Chưa có số điện thoại",
          avatar_url: result.customer?.avatar_url || null,
        },
        orders: result.orders,
        messages: result.messages,
        pagination: result.pagination,
      },
    });
  } catch (error) {
    next(error);
  }
};

// Khách hàng tự lấy danh sách tin nhắn của chính mình (10 tin mới nhất, kéo lên lấy tiếp)
export const getMyMessages = async (req, res, next) => {
  try {
    const customerId =
      req.user?.accountId || req.user?.account_id || req.user?.id;
    if (!customerId) {
      return res.status(401).json({
        success: false,
        message: "Không tìm thấy thông tin tài khoản người dùng!",
      });
    }
    const { before, limit } = req.query;
    const user = req.user;

    const result = await ConversationService.getCustomerMessages(
      user,
      String(customerId),
      {
        before,
        limit: limit ? Number(limit) : 10,
      },
    );

    const hasMessages =
      Array.isArray(result.messages) && result.messages.length > 0;

    return res.status(200).json({
      success: true,
      message: "Lấy danh sách tin nhắn thành công!",
      data: {
        conversation_id: result.conversation.conversation_id,
        customer_id: customerId,
        customer_name:
          result.customer?.full_name || result.conversation.customer_name,
        status: !before && !hasMessages ? "open" : result.conversation.status,
        messages: result.messages,
        pagination: result.pagination,
      },
    });
  } catch (error) {
    next(error);
  }
};

// Gửi 1 tin nhắn loại text
// - Nếu chưa có cuộc hội thoại thì tạo cuộc hội thoại mới và tạo tin nhắn mới
// - Nếu có đoạn hội thoại rồi thì chỉ cần thêm tin nhắn mới vào hội thoại
export const sendTextMessage = async (req, res, next) => {
  try {
    const user = req.user;
    const conversationId =
      req.params.conversationId ||
      req.params.id ||
      req.body.conversation_id ||
      req.body.conversationId ||
      null;

    const {
      content,
      customer_id,
      customerId,
      reply_to_message_id,
      replyToMessageId,
      sender_type,
    } = req.body;

    const result = await MessageService.sendTextMessage(user, {
      styling_metadata: req.body.styling_metadata,
      reply_product: parseJsonField(req.body.reply_product || req.body.replyProduct),
      conversation_id: conversationId,
      customer_id: customer_id || customerId,
      content,
      reply_to_message_id: reply_to_message_id || replyToMessageId,
      sender_type,
    });

    // Phát sự kiện realtime qua Socket.IO nếu có kết nối
    const io = req.app.get("io");
    if (io) {
      try {
        io.to(`conversation:${result.conversation.conversation_id}`).emit(
          "message:new",
          result.message,
        );
        notifyConversation(io, result.conversation);
      } catch (socketErr) {
        console.warn(
          "[sendTextMessage] Socket emission warning:",
          socketErr.message,
        );
      }
    }

    return res.status(201).json({
      success: true,
      message: result.is_new_conversation
        ? "Đã tạo cuộc hội thoại mới và gửi tin nhắn thành công!"
        : "Gửi tin nhắn thành công!",
      data: {
        message: result.message,
        conversation: result.conversation,
        is_new_conversation: result.is_new_conversation,
      },
    });
  } catch (error) {
    next(error);
  }
};

// Gửi tin nhắn đính kèm hình ảnh, video, tệp tin trực tiếp qua Multipart/Form-data
// Hỗ trợ gửi nhiều ảnh, video, tài liệu cùng lúc
export const sendAttachmentMessage = async (req, res, next) => {
  try {
    const user = req.user;
    const files =
      req.files && req.files.length > 0
        ? req.files
        : req.file
          ? [req.file]
          : [];

    const conversationId =
      req.params.conversationId ||
      req.params.id ||
      req.body.conversation_id ||
      req.body.conversationId ||
      null;

    let parsedAttachments = [];
    if (req.body.attachments) {
      try {
        parsedAttachments =
          typeof req.body.attachments === "string"
            ? JSON.parse(req.body.attachments)
            : req.body.attachments;
      } catch {}
    }

    let parsedFileUrls = [];
    if (req.body.file_urls || req.body.fileUrls) {
      try {
        const raw = req.body.file_urls || req.body.fileUrls;
        parsedFileUrls = typeof raw === "string" ? JSON.parse(raw) : raw;
      } catch {}
    }

    const {
      content,
      caption,
      customer_id,
      customerId,
      reply_to_message_id,
      replyToMessageId,
      sender_type,
      senderType,
      message_type,
      messageType,
      file_url,
      fileUrl,
      file_name,
      fileName,
      file_size,
      fileSize,
      file_type,
      fileType,
      mode, // 'single' (mặc định) hoặc 'separate'
    } = req.body;

    const sendMode = mode || req.query.mode || "single";
    const io = req.app.get("io");

    // Nếu người dùng chọn gửi từng file thành một tin nhắn độc lập
    if (
      sendMode === "separate" &&
      (files.length > 1 || parsedAttachments.length > 1)
    ) {
      const result = await MessageService.sendMultipleMediaMessages(user, {
        conversation_id: conversationId,
        customer_id: customer_id || customerId,
        files,
        attachments: parsedAttachments,
        content: content || caption || "",
        reply_to_message_id: reply_to_message_id || replyToMessageId,
        sender_type: sender_type || senderType || "user",
      });

      if (io) {
        try {
          result.messages.forEach((msg) => {
            io.to(`conversation:${result.conversation.conversation_id}`).emit(
              "message:new",
              msg,
            );
          });
          notifyConversation(io, result.conversation);
        } catch (socketErr) {
          console.warn(
            "[sendAttachmentMessage] Socket emission warning:",
            socketErr.message,
          );
        }
      }

      return res.status(201).json({
        success: true,
        message: result.is_new_conversation
          ? "Đã tạo cuộc hội thoại mới và gửi các tệp tin thành công!"
          : "Gửi các tệp tin thành công!",
        data: {
          messages: result.messages,
          message: result.messages[0],
          conversation: result.conversation,
          is_new_conversation: result.is_new_conversation,
          count: result.messages.length,
        },
      });
    }

    // Mặc định: Gửi 1 tin nhắn có đính kèm danh sách nhiều tệp tin
    const result = await MessageService.sendMediaMessage(user, {
      conversation_id: conversationId,
      customer_id: customer_id || customerId,
      files,
      file: files.length === 1 ? files[0] : null,
      attachments: parsedAttachments,
      file_urls: parsedFileUrls,
      file_url: file_url || fileUrl,
      file_name: file_name || fileName,
      file_size: file_size || fileSize,
      file_type: file_type || fileType,
      message_type: message_type || messageType,
      content: content || caption,
      reply_to_message_id: reply_to_message_id || replyToMessageId,
      reply_product: parseJsonField(req.body.reply_product || req.body.replyProduct),
      sender_type: sender_type || senderType || "user",
    });

    // Phát sự kiện realtime qua Socket.IO
    if (io) {
      try {
        io.to(`conversation:${result.conversation.conversation_id}`).emit(
          "message:new",
          result.message,
        );
        notifyConversation(io, result.conversation);
      } catch (socketErr) {
        console.warn(
          "[sendAttachmentMessage] Socket emission warning:",
          socketErr.message,
        );
      }
    }

    return res.status(201).json({
      success: true,
      message: result.is_new_conversation
        ? "Đã tạo cuộc hội thoại mới và gửi tệp tin thành công!"
        : "Gửi tệp tin thành công!",
      data: {
        message: result.message,
        conversation: result.conversation,
        is_new_conversation: result.is_new_conversation,
      },
    });
  } catch (error) {
    next(error);
  }
};

// Nhận xử lý cuộc trò chuyện và tự động gửi tin nhắn chào loại text
export const assignConversation = async (req, res, next) => {
  try {
    const conversationId =
      req.params.conversationId ||
      req.params.id ||
      req.body.conversation_id ||
      req.body.conversationId;
    const { staff_name, staffName, content } = req.body;
    const user = req.user;

    const result = await ConversationService.assignConversation(
      user,
      conversationId,
      {
        staff_name: staff_name || staffName,
        content,
      },
    );

    // Phát sự kiện realtime qua Socket.IO
    const io = req.app.get("io");
    if (io) {
      try {
        if (result.message) {
          io.to(`conversation:${result.conversation.conversation_id}`).emit(
            "message:new",
            result.message,
          );
        }
        notifyConversation(io, result.conversation);
      } catch (socketErr) {
        console.warn(
          "[assignConversation] Socket emission warning:",
          socketErr.message,
        );
      }
    }

    return res.status(200).json({
      success: true,
      message: result.message
        ? "Nhận xử lý cuộc trò chuyện và gửi tin nhắn chào thành công!"
        : "Nhận xử lý cuộc trò chuyện thành công!",
      data: {
        conversation: result.conversation,
        message: result.message || null,
        staff_name: result.staff_name,
      },
    });
  } catch (error) {
    next(error);
  }
};

// Đóng cuộc trò chuyện
export const closeConversation = async (req, res, next) => {
  try {
    const conversationId =
      req.params.conversationId ||
      req.params.id ||
      req.body?.conversation_id ||
      req.body?.conversationId ||
      req.query?.conversation_id ||
      req.query?.conversationId;
    const user = req.user;

    const updated = await ConversationService.closeConversation(
      user,
      conversationId,
    );

    const io = req.app.get("io");
    if (io) {
      try {
        io.to(`conversation:${updated.conversation_id}`)
          .to(`customer:${updated.customer_id}`)
          .to("support:staff")
          .emit("conversation:closed", {
            conversation_id: updated.conversation_id,
            customer_id: updated.customer_id,
            status: "closed",
          });
        notifyConversation(io, updated);
      } catch (socketErr) {
        console.warn(
          "[closeConversation] Socket emission warning:",
          socketErr.message,
        );
      }
    }

    return res.status(200).json({
      success: true,
      message: "Đã đóng cuộc trò chuyện thành công!",
      data: updated,
    });
  } catch (error) {
    next(error);
  }
};

// Trả lời (reply) một tin nhắn cụ thể (hỗ trợ text, emoji, một hoặc nhiều file đính kèm)
export const replyMessage = async (req, res, next) => {
  try {
    const user = req.user;
    const files =
      req.files && req.files.length > 0
        ? req.files
        : req.file
          ? [req.file]
          : [];

    const messageId =
      req.params.messageId ||
      req.params.id ||
      req.body.reply_to_message_id ||
      req.body.replyToMessageId ||
      null;

    const conversationId =
      req.params.conversationId ||
      req.body.conversation_id ||
      req.body.conversationId ||
      null;

    let parsedAttachments = [];
    if (req.body.attachments) {
      try {
        parsedAttachments =
          typeof req.body.attachments === "string"
            ? JSON.parse(req.body.attachments)
            : req.body.attachments;
      } catch {}
    }

    let parsedFileUrls = [];
    if (req.body.file_urls || req.body.fileUrls) {
      try {
        const raw = req.body.file_urls || req.body.fileUrls;
        parsedFileUrls = typeof raw === "string" ? JSON.parse(raw) : raw;
      } catch {}
    }

    const {
      content,
      caption,
      sender_type,
      senderType,
      message_type,
      messageType,
      file_url,
      fileUrl,
      file_name,
      fileName,
      file_size,
      fileSize,
      file_type,
      fileType,
    } = req.body;

    const result = await MessageService.replyMessage(user, {
      reply_to_message_id: messageId,
      reply_product: parseJsonField(req.body.reply_product || req.body.replyProduct),
      conversation_id: conversationId,
      content: content || caption,
      message_type: message_type || messageType,
      sender_type: sender_type || senderType || "user",
      files,
      file: files.length === 1 ? files[0] : null,
      attachments: parsedAttachments,
      file_urls: parsedFileUrls,
      file_url: file_url || fileUrl,
      file_name: file_name || fileName,
      file_size: file_size || fileSize,
      file_type: file_type || fileType,
    });

    // Phát sự kiện realtime qua Socket.IO
    const io = req.app.get("io");
    if (io) {
      try {
        io.to(`conversation:${result.conversation.conversation_id}`).emit(
          "message:new",
          result.message,
        );
        io.to(`conversation:${result.conversation.conversation_id}`).emit(
          "message:reply",
          result.message,
        );
        notifyConversation(io, result.conversation);
      } catch (socketErr) {
        console.warn(
          "[replyMessage] Socket emission warning:",
          socketErr.message,
        );
      }
    }

    return res.status(201).json({
      success: true,
      message: "Trả lời tin nhắn thành công!",
      data: {
        message: result.message,
      },
    });
  } catch (error) {
    next(error);
  }
};

// Đồng bộ tin nhắn của khách hàng từ localStorage vào DB sau khi đăng nhập
export const syncGuestMessages = async (req, res, next) => {
  try {
    const user = req.user;
    const result = await MessageService.syncGuestMessages(user, {
      messages: req.body?.messages,
      handoff_to_staff: Boolean(req.body?.handoff_to_staff),
    });

    const io = req.app.get("io");
    if (io) {
      try {
        for (const msg of result.messages) {
          io.to(`conversation:${result.conversation.conversation_id}`).emit(
            "message:new",
            msg,
          );
        }
        notifyConversation(io, result.conversation);
      } catch (socketErr) {
        console.warn(
          "[syncGuestMessages] Socket emission warning:",
          socketErr.message,
        );
      }
    }

    return res.status(201).json({
      success: true,
      message: "Đồng bộ lịch sử trò chuyện thành công!",
      data: result,
    });
  } catch (error) {
    next(error);
  }
};
