import { Fragment, useState, useRef, useEffect, useCallback } from "react";
import { Link } from "react-router-dom";
import { productGroups, latestStylingState, stylingMetadata } from './styling';
import {
  sendMessageToBot,
  endBotSession,
  sendBotEndSessionBeacon,
} from "../../services/chatbot.service";
import {
  getMyMessages,
  sendTextMessage,
  sendAttachmentMessage,
  replyMessage,
  reactToMessage,
  removeReaction,
  syncGuestMessages,
} from "../../services/chat.service";
import { createChatSocket } from "../../socket/chat.socket";
import { getUser, isLoggedIn } from "../../utils/auth";
import {
  ReactionPicker,
  ReactionBadge,
  ReactionDetailModal,
} from "../SupportChat/MessageReaction";
import { toast } from "react-toastify";
import ProductImage from "../common/ProductImage";
import { parseChatDate, formatChatTime } from "../../utils/chatTime";

import BOT_AVATAR from "../../assets/images/default-chatbot.png";
import CHATBOT_ICON from "../../assets/images/chatbot.png";

// Helper nén nhẹ và chuyển ảnh sang base64 để gửi tới AI Vision
function readImageForAi(file, maxDim = 1024, quality = 0.85) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("Không đọc được file ảnh"));
    reader.onload = () => {
      const originalDataUrl = String(reader.result || "");
      const img = new Image();
      img.onload = () => {
        try {
          const scale = Math.min(
            1,
            maxDim / Math.max(img.width || 1, img.height || 1),
          );
          const width = Math.max(1, Math.round((img.width || 1) * scale));
          const height = Math.max(1, Math.round((img.height || 1) * scale));
          const canvas = document.createElement("canvas");
          canvas.width = width;
          canvas.height = height;
          const ctx = canvas.getContext("2d");
          if (!ctx) throw new Error("Canvas unavailable");
          ctx.drawImage(img, 0, 0, width, height);
          const mimeType = "image/jpeg";
          const dataUrl = canvas.toDataURL(mimeType, quality);
          const base64 = dataUrl.split(",")[1] || "";
          resolve({ data: base64, mime_type: mimeType, dataUrl });
        } catch {
          const [header, base64 = ""] = originalDataUrl.split(",");
          const mimeMatch = header.match(/data:(.*?);base64/);
          resolve({
            data: base64,
            mime_type: mimeMatch?.[1] || file.type || "image/jpeg",
            dataUrl: originalDataUrl,
          });
        }
      };
      img.onerror = () => {
        const [header, base64 = ""] = originalDataUrl.split(",");
        const mimeMatch = header.match(/data:(.*?);base64/);
        resolve({
          data: base64,
          mime_type: mimeMatch?.[1] || file.type || "image/jpeg",
          dataUrl: originalDataUrl,
        });
      };
      img.src = originalDataUrl;
    };
    reader.readAsDataURL(file);
  });
}

// Helper định dạng kích thước tệp tin (KB, MB)
function formatFileSize(bytes) {
  if (!bytes || isNaN(bytes)) return "";
  const num = Number(bytes);
  if (num < 1024) return `${num} B`;
  if (num < 1024 * 1024) return `${(num / 1024).toFixed(1)} KB`;
  return `${(num / (1024 * 1024)).toFixed(1)} MB`;
}

// Render văn bản có hỗ trợ in đậm **...**
function renderFormattedText(text) {
  if (!text) return null;
  const parts = String(text).split(/(\*\*[^*]+\*\*)/g);
  return parts.map((part, idx) => {
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      return <strong key={idx}>{part.slice(2, -2)}</strong>;
    }
    return <span key={idx}>{part}</span>;
  });
}

// Tóm tắt mô tả sản phẩm ngắn gọn, dễ đọc (khoảng 1 câu ngắn <= 85 ký tự)
function summarizeProductDescription(desc, maxLen = 85) {
  const clean = String(desc || "")
    .replace(/\s+/g, " ")
    .trim();
  if (!clean) return "";

  const firstSentence = clean.split(/(?<=[.!?])\s+/)[0] || clean;
  if (firstSentence.length <= maxLen) return firstSentence;

  const sliced = firstSentence.slice(0, maxLen);
  const lastComma = sliced.lastIndexOf(",");
  if (lastComma >= 35) {
    return `${sliced.slice(0, lastComma).trim()}.`;
  }
  const lastSpace = sliced.lastIndexOf(" ");
  return `${(lastSpace > 30 ? sliced.slice(0, lastSpace) : sliced).trim()}...`;
}

// Tách câu hỏi cuối cùng trong phản hồi AI (bỏ vế nhắc lại số đo ở đầu câu nếu có)
function extractFocusQuestion(text) {
  const raw = String(text || "")
    .replace(/<<QUICK_REPLIES>>[\s\S]*?(?:<<\/QUICK_REPLIES>>|$)/gi, "")
    .trim();
  if (!raw) return "";

  const lines = raw
    .split(/\r?\n+/)
    .map((line) => line.trim())
    .filter(Boolean);
  const sentences = [];
  for (const line of lines) {
    const parts = line
      .split(/(?<=[.!?])\s+/)
      .map((p) => p.trim())
      .filter(Boolean);
    sentences.push(...(parts.length > 0 ? parts : [line]));
  }

  const questionSentences = sentences.filter((s) => s.includes("?"));
  const focus =
    questionSentences.length > 0
      ? questionSentences[questionSentences.length - 1]
      : sentences[sentences.length - 1] || raw;
  const stripped = focus
    .replace(
      /^\s*(?:với|theo|dựa trên|dựa vào)?\s*(?:chiều cao|cân nặng|số đo|thông số)[^,?]*,\s*/i,
      "",
    )
    .trim();
  return stripped || focus;
}

function matchOrderedOptions(text, patterns) {
  const matched = [];
  const seen = new Set();
  for (const [regex, label] of patterns) {
    const m = regex.exec(text);
    if (m && !seen.has(label)) {
      seen.add(label);
      matched.push([m.index, label]);
    }
  }
  matched.sort((a, b) => a[0] - b[0]);
  return matched.map((item) => item[1]);
}

const SINGLE_PRODUCT_ONLY_QUICK_REPLY_RE =
  /(?:tư\s*vấn|chọn|hỏi|xem|bảng|mặc)\s*(?:lại\s*)?(?:chọn\s*)?size|\bsize\s*(?:nào|phù\s*hợp|giúp)|\bsố\s*đo\b|chốt\s*(?:đơn|mẫu|luôn|ngay)|lên\s*đơn|đặt\s*(?:hàng|mua|luôn|ngay)|mua\s*(?:ngay|luôn|mẫu\s*này)|thêm\s*vào\s*giỏ|thanh\s*toán|phụ\s*kiện|phối\s*(?:đồ|cùng|kèm)|mix\s*đồ|cách\s*phối/i;

const DISALLOWED_QUICK_REPLY_RE = /so\s*sánh/i;

const ACCESSORY_QUICK_REPLY_LABEL = "Gợi ý phụ kiện đi kèm";
const ACCESSORY_ADVICE_ITEM_RE =
  /(?:trang\s*sức|khuyên\s*tai|dây\s*chuyền|vòng\s*tay|giày|sandal|túi\s*xách|clutch|\bnón\b|\bmũ\b|mắt\s*kính|kính\s*mát)/gi;

function isAccessoryAdviceText(text) {
  const raw = String(text || "");
  if (!/phụ\s*kiện/i.test(raw)) return false;
  const matches = new Set(
    Array.from(raw.matchAll(ACCESSORY_ADVICE_ITEM_RE), (m) =>
      m[0].toLowerCase(),
    ),
  );
  return matches.size >= 2;
}

function filterMultiProductQuickReplies(chips, productCount = 0) {
  if (!Array.isArray(chips)) return [];
  const allowed = chips.filter(
    (chip) => typeof chip === "string" && !DISALLOWED_QUICK_REPLY_RE.test(chip),
  );
  if (productCount < 2) return allowed;
  return allowed.filter(
    (chip) => !SINGLE_PRODUCT_ONLY_QUICK_REPLY_RE.test(chip),
  );
}

// Gợi ý các nút tương tác nhanh bám sát câu hỏi cuối cùng của AI, tránh lan man
function buildContextualQuickReplies(text, productCount = 0) {
  const focus = extractFocusQuestion(text);
  if (!focus) return [];
  const lower = focus.toLowerCase();

  if (
    isAccessoryAdviceText(text) &&
    !/dịp nào|bối cảnh|hoàn cảnh|mặc đi đâu/i.test(lower)
  ) {
    return ["Tư vấn chọn size mẫu này", "Lên đơn mẫu này", "Xem mẫu khác nhé"];
  }

  // 1. Đề xuất phối đồ / kết hợp trang phục (chỉ khi là câu đề nghị Có/Không, không phải câu hỏi "mẫu nào")
  const asksPickItem =
    /(?:thích|ưng|chọn|ấn\s*tượng|quan\s*tâm)\s*(?:với\s*)?(?:mẫu|bộ|chiếc|cái|set|áo|váy|đầm|quần|chân\s*váy)[^?]{0,40}\bnào\b/i.test(
      focus,
    );
  if (
    /phối cùng|áo phối|kết hợp|mix đồ|phối đồ|mặc cùng/i.test(lower) &&
    !asksPickItem &&
    /có muốn|muốn mình|gợi ý thêm|không ạ|chưa ạ/i.test(lower)
  ) {
    return ["Có, gợi ý giúp mình", "Không cần đâu", "Xem mẫu khác nhé"];
  }

  // 2. Bám sát đúng tiêu chí mà câu hỏi cuối cùng đang hỏi
  const dimensionMatches = [];

  const catOpts = matchOrderedOptions(focus, [
    [/(?<![\p{L}\p{N}_])(?:set\s*đồ|bộ\s*đồ|set)(?![\p{L}\p{N}_])/iu, "Set đồ"],
    [/(?<![\p{L}\p{N}_])chân\s*váy(?![\p{L}\p{N}_])/iu, "Chân váy"],
    [
      /(?<![\p{L}\p{N}_])(?:váy\s*đầm|váy\s*liền|đầm)(?![\p{L}\p{N}_])/iu,
      "Váy / Đầm",
    ],
    [/(?<!chân\s)(?<![\p{L}\p{N}_])váy(?![\p{L}\p{N}_])/iu, "Váy / Đầm"],
    [/(?<![\p{L}\p{N}_])(?:áo\s*khoác|blazer)(?![\p{L}\p{N}_])/iu, "Áo khoác"],
    [/(?<![\p{L}\p{N}_])áo\s*sơ\s*mi(?![\p{L}\p{N}_])/iu, "Áo sơ mi"],
    [/(?<![\p{L}\p{N}_])áo\s*thun(?![\p{L}\p{N}_])/iu, "Áo thun"],
    [/(?<![\p{L}\p{N}_])quần(?![\p{L}\p{N}_])/iu, "Quần"],
    [
      /(?<![\p{L}\p{N}_])áo(?!\s*(?:khoác|sơ\s*mi|thun))(?![\p{L}\p{N}_])/iu,
      "Áo",
    ],
    [/(?<![\p{L}\p{N}_])jumpsuit(?![\p{L}\p{N}_])/iu, "Jumpsuit"],
  ]);
  const asksCategory =
    /loại trang phục|món đồ nào|kiểu đồ nào|thích mặc gì|tìm món gì|đồ gì/i.test(
      lower,
    );
  if (catOpts.length >= 2) {
    dimensionMatches.push(catOpts.slice(0, 4));
  } else if (asksCategory) {
    dimensionMatches.push(["Set đồ", "Váy / Đầm", "Áo", "Quần"]);
  }

  const occOpts = matchOrderedOptions(focus, [
    [/đi làm|công sở|văn phòng/i, "Đi làm / Công sở"],
    [/đi chơi|cafe|dạo phố|hẹn hò/i, "Đi chơi / Cafe"],
    [/dự tiệc|đi tiệc|tiệc cưới|đám cưới|sự kiện/i, "Dự tiệc"],
    [/du lịch|đi biển/i, "Du lịch / Đi biển"],
    [/đi học/i, "Đi học"],
    [/hằng ngày|hàng ngày|thường ngày|ở nhà/i, "Mặc hằng ngày"],
  ]);
  const asksOccasion = /dịp nào|mục đích|mặc đi đâu|hoàn cảnh/i.test(lower);
  if (occOpts.length >= 2) {
    dimensionMatches.push(occOpts.slice(0, 4));
  } else if (asksOccasion) {
    dimensionMatches.push(
      occOpts.length > 0
        ? occOpts
        : [
          "Đi làm / Công sở",
          "Đi chơi / Cafe",
          "Dự tiệc",
          "Du lịch / Đi biển",
        ],
    );
  }

  const styleOpts = matchOrderedOptions(focus, [
    [/năng động|trẻ trung/i, "Năng động trẻ trung"],
    [/thanh lịch|tối giản|nhẹ nhàng|basic/i, "Thanh lịch tối giản"],
    [/nữ tính|dịu dàng|bánh bèo|tiểu thư/i, "Nữ tính dịu dàng"],
    [/cá tính|streetwear/i, "Cá tính"],
    [/sang trọng|quyến rũ|trưởng thành/i, "Sang trọng"],
  ]);
  const asksStyle = /phong cách|gu nào|gu thời trang|gu ăn mặc|style nào/i.test(
    lower,
  );
  if (styleOpts.length >= 2) {
    dimensionMatches.push(styleOpts.slice(0, 4));
  } else if (asksStyle) {
    dimensionMatches.push(
      styleOpts.length > 0
        ? styleOpts
        : [
          "Năng động trẻ trung",
          "Thanh lịch tối giản",
          "Nữ tính dịu dàng",
          "Cá tính",
        ],
    );
  }

  const lengthOpts = matchOrderedOptions(focus, [
    [
      /dáng ngắn|ngắn trên gối|váy ngắn|chân váy ngắn|(?<![\p{L}\p{N}_])ngắn(?![\p{L}\p{N}_])/iu,
      "Dáng ngắn",
    ],
    [
      /dáng dài|(?<![\p{L}\p{N}_])midi(?![\p{L}\p{N}_])|(?<![\p{L}\p{N}_])maxi(?![\p{L}\p{N}_])|qua gối|(?<![\p{L}\p{N}_])dài(?![\p{L}\p{N}_])/iu,
      "Dáng dài / Midi",
    ],
  ]);
  const fitOpts = matchOrderedOptions(focus, [
    [
      /(?:phom|form|dáng)?\s*ôm(?:\s*tôn dáng|\s*sát|\s*vừa)?/i,
      "Phom ôm tôn dáng",
    ],
    [
      /(?:phom|form|dáng)?\s*(?:suông|rộng|oversize|thoải mái)/i,
      "Phom suông thoải mái",
    ],
    [/(?:phom|form|dáng)?\s*(?:xòe|bồng xòe|chữ a)/i, "Phom xòe / Chữ A"],
  ]);
  const asksFit = /phom dáng|form dáng|độ dài|kiểu dáng nào/i.test(lower);
  if (lengthOpts.length >= 2 && fitOpts.length === 0) {
    dimensionMatches.push([...lengthOpts, "Xem cả hai"]);
  } else if (fitOpts.length >= 2 && lengthOpts.length === 0) {
    dimensionMatches.push([...fitOpts.slice(0, 3), "Xem cả hai"].slice(0, 4));
  } else if (lengthOpts.length > 0 && fitOpts.length > 0) {
    dimensionMatches.push(
      [...fitOpts.slice(0, 2), ...lengthOpts.slice(0, 2)].slice(0, 4),
    );
  } else if (asksFit) {
    dimensionMatches.push([
      "Váy / Áo dáng ngắn",
      "Dáng midi / dài",
      "Phom ôm tôn dáng",
      "Phom suông / xòe",
    ]);
  }

  const colorOpts = matchOrderedOptions(focus, [
    [/tông sáng|màu sáng|pastel/i, "Tông sáng / Pastel"],
    [
      /tông tối|màu tối|trung tính|đen|trắng|(?<![\p{L}\p{N}_])be(?![\p{L}\p{N}_])/iu,
      "Tông tối / Trung tính",
    ],
    [/nổi bật|họa tiết|màu nổi/i, "Màu nổi bật / Họa tiết"],
  ]);
  const asksColor = /màu gì|màu nào|tông màu|màu sắc/i.test(lower);
  if (colorOpts.length >= 2) {
    dimensionMatches.push(colorOpts.slice(0, 4));
  } else if (asksColor) {
    dimensionMatches.push([
      "Tông sáng / Pastel",
      "Tông tối / Trung tính",
      "Họa tiết nổi bật",
    ]);
  }

  if (
    /chất liệu|chất vải/i.test(lower) ||
    (lower.includes("thoáng mát") && lower.includes("đứng phom"))
  ) {
    dimensionMatches.push([
      "Chất thoáng mát (voan, cotton)",
      "Chất đứng phom (tweed, kaki)",
    ]);
  }

  if (/ngân sách|tầm giá|mức giá|khoảng giá|bao nhiêu tiền/i.test(lower)) {
    dimensionMatches.push(["Dưới 500k", "500k - 1 triệu", "Trên 1 triệu"]);
  }

  if (dimensionMatches.length === 1) {
    return dimensionMatches[0].slice(0, 4);
  }
  if (dimensionMatches.length >= 2) {
    const combined = [];
    for (const opts of dimensionMatches.slice(0, 2)) {
      for (const opt of opts.slice(0, 2)) {
        if (!combined.includes(opt)) combined.push(opt);
      }
    }
    return combined.slice(0, 4);
  }

  // 3. Hỏi số đo / chiều cao / cân nặng để chọn size: để khách tự nhập số đo, không gợi ý nút lan man
  const hasMeasurementTerm =
    /chiều cao|cân nặng|số đo|vòng eo|vòng ngực|vòng hông|chọn size|tư vấn size/i.test(
      lower,
    );
  const asksForMeasurement =
    /cho mình biết|cho mình xin|cho shop|chia sẻ|cung cấp|gửi thêm|nhắn thêm|hỏi thêm|cao bao nhiêu|nặng bao nhiêu|bao nhiêu kg/i.test(
      lower,
    ) ||
    (focus.includes("?") && /chọn size|tư vấn size|số đo/i.test(lower));
  if (hasMeasurementTerm && asksForMeasurement) {
    return [];
  }

  // 4. Đang gợi ý danh sách sản phẩm (2+ sản phẩm: không gợi ý tư vấn size, chốt đơn, phụ kiện, so sánh)
  if (productCount >= 2) {
    return ["Lọc theo tầm giá", "Xem mẫu khác nhé"];
  }

  // 5. Câu đề nghị Có / Không hoặc tư vấn tập trung 1 sản phẩm
  const isYesNoOffer =
    /(không|chưa)(\s*ạ)?\s*\??\s*[^\p{L}\p{N}]*$/iu.test(focus) ||
    /bạn (có )?muốn|gợi ý thêm|muốn mình|tìm mẫu khác|xem thêm/i.test(lower);
  if (productCount === 1 && !isAccessoryAdviceText(text)) {
    if (isYesNoOffer) {
      return [
        "Có, mình muốn xem",
        ACCESSORY_QUICK_REPLY_LABEL,
        "Cho mình xem mẫu khác",
      ];
    }
    return [
      "Tư vấn chọn size mẫu này",
      ACCESSORY_QUICK_REPLY_LABEL,
      "Xem mẫu khác nhé",
    ];
  }
  if (productCount > 0 || isYesNoOffer) {
    return ["Có, mình muốn xem", "Không, cảm ơn nhé", "Cho mình xem mẫu khác"];
  }
  return [];
}

// Tách lời mở đầu, mô tả từng sản phẩm và câu kết từ phản hồi AI khi có danh sách sản phẩm
function parseBotProductMessage(text, products) {
  const raw = String(text || "").trim();
  if (!raw || !Array.isArray(products) || products.length === 0) {
    return { introText: raw, outroText: "", descriptionsByProductId: {} };
  }

  const numberedRegex =
    /(?:^|\s)(\d+)\.\s*(?:\*\*)?([^:\n*–-]{2,120}?)(?:\*\*)?\s*[:–-]\s*/g;
  const bulletRegex =
    /(?:^|\n)\s*[-*•]\s*(?:\*\*)?([^:\n*]{2,120}?)(?:\*\*)?(?:\s*[:–-]\s*|\s*$)/g;

  let matches = Array.from(raw.matchAll(numberedRegex));
  let isBulletMode = false;
  if (matches.length === 0) {
    matches = Array.from(raw.matchAll(bulletRegex));
    isBulletMode = matches.length > 0;
  }
  if (matches.length === 0) {
    return { introText: raw, outroText: "", descriptionsByProductId: {} };
  }

  const introText = raw.slice(0, matches[0].index).trim();
  let outroText = "";
  const extractedItems = [];

  for (let i = 0; i < matches.length; i++) {
    const match = matches[i];
    const name = (isBulletMode ? match[1] : match[2]).trim();
    const descStart = match.index + match[0].length;
    const descEnd = i + 1 < matches.length ? matches[i + 1].index : raw.length;
    let desc = raw.slice(descStart, descEnd).trim();

    if (i === matches.length - 1 && desc) {
      const newlineSplit = desc.match(/^([\s\S]*?)\n+([^\n]+)$/);
      if (newlineSplit) {
        desc = newlineSplit[1].trim();
        outroText = newlineSplit[2].trim();
      } else {
        const questionSplit = desc.match(
          /^([\s\S]*?[.!])\s+([^.!?]*\?[\s\S]*)$/,
        );
        if (questionSplit) {
          desc = questionSplit[1].trim();
          outroText = questionSplit[2].trim();
        }
      }
    }

    // Bỏ qua mô tả kiểu thô chỉ chứa giá / tồn kho (vd: "1.449.000đ [Còn 200 sản phẩm]")
    if (/^[\d.,]+\s*đ\b.*(?:\[Còn\s+\d+\s+sản phẩm\]|\[Tạm hết hàng\])?$/i.test(desc)) {
      desc = "";
    }

    extractedItems.push({ name, desc });
  }

  const normalize = (s) =>
    String(s || "")
      .toLowerCase()
      .replace(/\s+/g, " ")
      .trim();
  const extractSkus = (s) =>
    new Set(
      (String(s || "").match(/\b[a-z]{1,5}[-_]?\d{2,7}\b/gi) || []).map((t) =>
        t.replace(/[-_]/g, "").toLowerCase(),
      ),
    );

  const descriptionsByProductId = {};
  for (const product of products) {
    const pName = normalize(product.product_name);
    const pSkus = extractSkus(product.product_name);
    if (!pName && pSkus.size === 0) continue;
    const matchedItem = extractedItems.find((item) => {
      const iName = normalize(item.name);
      if (iName && pName && (pName.includes(iName) || iName.includes(pName))) {
        return true;
      }
      if (pSkus.size > 0) {
        const iSkus = extractSkus(item.name);
        for (const sku of pSkus) {
          if (iSkus.has(sku)) return true;
        }
      }
      return false;
    });
    if (matchedItem?.desc) {
      descriptionsByProductId[String(product.product_id || product.id)] =
        matchedItem.desc;
    }
  }

  return {
    introText: introText || "Selene gợi ý một số sản phẩm phù hợp cho bạn:",
    outroText,
    descriptionsByProductId,
  };
}

const IMAGE_ATTACHMENT_EXTS = new Set([
  "jpg",
  "jpeg",
  "png",
  "webp",
  "gif",
  "svg",
  "bmp",
  "heic",
  "avif",
]);

function isImageAttachment(att) {
  if (!att?.file_url) return false;
  const attType = String(att.file_type || "").toLowerCase();
  if (attType.startsWith("image/")) return true;
  const rawName = String(att.file_name || att.file_url || "");
  const ext = rawName.split(".").pop()?.split("?")[0]?.toLowerCase() || "";
  return IMAGE_ATTACHMENT_EXTS.has(ext);
}

// Trích xuất thông tin media từ tin nhắn (ảnh, video, file, audio, danh sách attachments)
function resolveMedia(message) {
  let fileUrl = message.file_url || null;
  let fileName = message.file_name || null;
  let fileSize = message.file_size || null;
  let fileType = message.file_type || null;
  let messageType = message.message_type || "text";
  let caption = message.content || message.text || "";

  let attachmentsList = Array.isArray(message.attachments)
    ? message.attachments
    : [];

  if (attachmentsList.length > 0) {
    const firstAtt = attachmentsList[0];
    fileUrl = fileUrl || firstAtt.file_url;
    fileName = fileName || firstAtt.file_name;
    fileSize = fileSize || firstAtt.file_size;
    fileType = fileType || firstAtt.file_type;
  }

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

  if (!fileUrl && typeof caption === "string" && caption.startsWith("http")) {
    fileUrl = caption;
  }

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

const GUEST_CHAT_STORAGE_KEY = "selene_chatbot_guest_messages";
const GUEST_PENDING_HANDOFF_KEY = "selene_chatbot_guest_pending_handoff";
const getHandoffStorageKey = (convId) => `selene_handoff_${convId}`;

function loadGuestMessages() {
  try {
    const raw = localStorage.getItem(GUEST_CHAT_STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

// Giữ giao diện chat mẫu, nhận văn bản, tệp tin và sản phẩm riêng từ API của Selene.
function Chatbot() {
  const [handedOffToStaff, setHandedOffToStaff] = useState(false);
  const [message, setMessage] = useState("");
  const [messages, setMessages] = useState(() =>
    !isLoggedIn() ? loadGuestMessages() : [],
  );
  const [open, setOpen] = useState(false);
  const [pendingAiCount, setPendingAiCount] = useState(0);
  const isWaitingForAi = pendingAiCount > 0;
  const [isLoadingMessages, setIsLoadingMessages] = useState(false);
  const [pagination, setPagination] = useState(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [conversationStatus, setConversationStatus] = useState("open");
  const [conversationId, setConversationId] = useState(null);
  const [selectedFiles, setSelectedFiles] = useState([]);
  const [filePreviews, setFilePreviews] = useState([]);
  const [unreadCount, setUnreadCount] = useState(0);
  const [replyingTo, setReplyingTo] = useState(null);

  // Biểu cảm tin nhắn (Reaction)
  const [activePickerMessageId, setActivePickerMessageId] = useState(null);
  const [detailModalMessageId, setDetailModalMessageId] = useState(null);
  const [cardReactions, setCardReactions] = useState({});

  const [authState, setAuthState] = useState(() => ({
    loggedIn: isLoggedIn(),
    user: getUser(),
  }));
  const loggedIn = authState.loggedIn;
  const currentUser = authState.user;
  const currentAccountId =
    currentUser?.accountId || currentUser?.account_id || currentUser?.id;
  const currentUserRole = (currentUser?.role || "customer").toLowerCase();

  const [showScrollBottom, setShowScrollBottom] = useState(false);

  const messagesEndRef = useRef(null);
  const messagesContainerRef = useRef(null);
  const isAtBottomRef = useRef(true);
  const shouldScrollToBottomRef = useRef(false);
  const inFlightSendCountRef = useRef(0);
  const pendingAiCountRef = useRef(0);
  const userSendQueueRef = useRef(Promise.resolve());
  const localMsgSeqRef = useRef(0);
  const syncingGuestRef = useRef(false);
  const fileInputRef = useRef(null);
  const inputRef = useRef(null);
  const socketRef = useRef(null);
  const conversationIdRef = useRef(null);
  const openRef = useRef(open);
  const messagesRef = useRef(messages);
  const pendingAiImagesRef = useRef([]);
  const pendingOptimisticQueueRef = useRef([]);
  const optimisticBlobUrlsRef = useRef([]);
  const guestStylingSessionRef = useRef(null);
  if (!guestStylingSessionRef.current) {
    guestStylingSessionRef.current = loadGuestMessages().findLast?.(m => m.styling_state)?.styling_state?.session_id || `guest-${crypto.randomUUID()}`;
  }
  useEffect(() => { pendingAiImagesRef.current = []; }, [currentAccountId]);
  useEffect(() => {
    return () => {
      optimisticBlobUrlsRef.current.forEach((url) => {
        try {
          URL.revokeObjectURL(url);
        } catch {
          // Ignore revoke error
        }
      });
      optimisticBlobUrlsRef.current = [];
    };
  }, []);

  useEffect(() => {
    const syncAuthState = () => {
      setAuthState({
        loggedIn: isLoggedIn(),
        user: getUser(),
      });
    };
    window.addEventListener("selene-auth-changed", syncAuthState);
    window.addEventListener("login-success", syncAuthState);
    window.addEventListener("storage", syncAuthState);
    return () => {
      window.removeEventListener("selene-auth-changed", syncAuthState);
      window.removeEventListener("login-success", syncAuthState);
      window.removeEventListener("storage", syncAuthState);
    };
  }, []);

  useEffect(() => {
    messagesRef.current = messages;
    if (!isLoggedIn()) {
      try {
        const toStore = messages.slice(-30);
        localStorage.setItem(GUEST_CHAT_STORAGE_KEY, JSON.stringify(toStore));
      } catch {
        // Nếu vượt quota localStorage thì giữ lại 10 tin gần nhất
        try {
          localStorage.setItem(
            GUEST_CHAT_STORAGE_KEY,
            JSON.stringify(messages.slice(-10)),
          );
        } catch {
          // Bỏ qua nếu vẫn không thể ghi
        }
      }
    }
  }, [messages]);

  useEffect(() => {
    const handlePageHide = () => {
      const currentMsgs = messagesRef.current;
      const hasAiMsg = currentMsgs.some(
        (m) =>
          m.sender_role === "ai" || m.sender_type === "ai" || m.role === "bot",
      );
      if (!hasAiMsg || !conversationIdRef.current || !currentAccountId) {
        return;
      }
      const formatted = currentMsgs
        .slice(-10)
        .map((m) => ({
          role:
            m.sender_role === "customer" || m.role === "user"
              ? "user"
              : "assistant",
          text: m.content || m.text || "",
        }))
        .filter((m) => m.text);
      sendBotEndSessionBeacon({
        session_id: conversationIdRef.current,
        user_id: currentAccountId,
        messages: formatted,
      });
    };
    window.addEventListener("pagehide", handlePageHide);
    return () => window.removeEventListener("pagehide", handlePageHide);
  }, [currentAccountId]);

  // Tự động focus ô nhập khi người dùng bấm reply
  useEffect(() => {
    if (replyingTo) {
      inputRef.current?.focus();
    }
  }, [replyingTo]);

  // Chuẩn hóa thông tin sản phẩm được tag trong reply (nếu có)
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
      (Array.isArray(raw.payload?.image_urls)
        ? raw.payload.image_urls[0]
        : raw.payload?.image_urls) ||
      null;
    const currentPrice = Number(raw.discount_price ?? raw.original_price ?? 0);
    const originalPrice = Number(raw.original_price ?? 0);
    return {
      id: productId,
      product_id: productId,
      product_name: productName,
      image_url: imageUrl,
      original_price: Number.isFinite(originalPrice) && originalPrice > 0 ? originalPrice : null,
      discount_price:
        raw.discount_price != null && Number.isFinite(Number(raw.discount_price))
          ? Number(raw.discount_price)
          : null,
      currentPrice: Number.isFinite(currentPrice) && currentPrice > 0 ? currentPrice : 0,
      hasDiscount: originalPrice > currentPrice && currentPrice > 0,
    };
  };

  // Trích xuất text xem trước của tin nhắn reply
  const getReplyPreview = (msg) => {
    if (!msg) return "";
    const replyProduct = extractReplyProduct(msg);
    if (replyProduct) {
      return replyProduct.currentPrice > 0
        ? `${replyProduct.product_name} (${replyProduct.currentPrice.toLocaleString("vi-VN")} đ)`
        : replyProduct.product_name;
    }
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
    const rawText = String(msg.content || msg.text || "")
      .replace(/<<QUICK_REPLIES>>[\s\S]*?(?:<<\/QUICK_REPLIES>>|$)/gi, "")
      .replace(/\*\*([^*]+)\*\*/g, "$1")
      .replace(/\*([^*\n]+)\*/g, "$1")
      .replace(/`([^`\n]+)`/g, "$1")
      .replace(/\s+/g, " ")
      .trim();
    return rawText || "Tin nhắn";
  };

  // Xác định tên người gửi của tin nhắn được reply
  const getReplySenderName = (replyObj) => {
    if (!replyObj) return "Tin nhắn";
    if (
      replyObj.sender_type === "ai" ||
      replyObj.sender_role === "ai" ||
      replyObj.role === "bot"
    ) {
      return "Selene AI";
    }
    if (replyObj.sender_role === "customer" || replyObj.role === "user") {
      return "Bạn";
    }
    if (replyObj.sender_role === "staff" || replyObj.sender_role === "admin") {
      return "Nhân viên hỗ trợ";
    }
    return "Selene AI";
  };

  // Xử lý sự kiện cuộn tin nhắn để xác định vị trí của người dùng
  const handleScroll = () => {
    const el = messagesContainerRef.current;
    if (!el) return;
    const distanceToBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    const atBottom = distanceToBottom <= 80;
    isAtBottomRef.current = atBottom;
    setShowScrollBottom(distanceToBottom > 120);
  };

  // Cuộn xuống tin nhắn mới nhất
  const scrollToBottom = (behavior = "smooth") => {
    isAtBottomRef.current = true;
    setShowScrollBottom(false);
    messagesEndRef.current?.scrollIntoView({
      behavior,
      block: "nearest",
    });
  };

  // Cuộn mượt đến tin nhắn gốc khi bấm vào trích dẫn reply
  const scrollToMessage = async (targetMessageId) => {
    if (!targetMessageId) return;
    shouldScrollToBottomRef.current = false;
    isAtBottomRef.current = false;
    const element = document.getElementById(`chatbot-msg-${targetMessageId}`);
    if (element) {
      element.scrollIntoView({ behavior: "smooth", block: "center" });
      const bubble = element.querySelector(".bubble");
      if (bubble) {
        bubble.classList.add("chatbot-bubble-highlight");
        setTimeout(() => {
          bubble.classList.remove("chatbot-bubble-highlight");
        }, 1800);
      }
      return;
    }

    // Nếu tin nhắn nằm ở phần cũ hơn chưa tải
    if (pagination?.has_more !== false && !loadingMore) {
      setLoadingMore(true);
      try {
        let found = false;
        let cursor = pagination?.next_cursor || pagination?.oldest_message_id;
        let hasMore = true;
        let attempts = 0;

        while (!found && hasMore && attempts < 10) {
          attempts += 1;
          const res = await getMyMessages({ before: cursor, limit: 25 });
          const data = res?.data?.data;
          const batch = data?.messages || [];
          if (!batch.length) break;

          hasMore = Boolean(data?.pagination?.has_more);
          cursor =
            data?.pagination?.next_cursor ||
            data?.pagination?.oldest_message_id;

          setMessages((prev) => {
            const map = new Map();
            batch.forEach((m) => {
              if (m.message_id) map.set(String(m.message_id), m);
            });
            (prev || []).forEach((m) => {
              if (m.message_id) map.set(String(m.message_id), m);
            });
            return Array.from(map.values()).sort(
              (a, b) =>
                (parseChatDate(a.created_at)?.getTime() || 0) -
                (parseChatDate(b.created_at)?.getTime() || 0),
            );
          });
          setPagination(data?.pagination || null);

          if (
            batch.some((m) => String(m.message_id) === String(targetMessageId))
          ) {
            found = true;
            break;
          }
        }

        if (found) {
          let retry = 0;
          const scroll = () => {
            const el = document.getElementById(
              `chatbot-msg-${targetMessageId}`,
            );
            if (el) {
              el.scrollIntoView({ behavior: "smooth", block: "center" });
              const bubble = el.querySelector(".bubble");
              if (bubble) {
                bubble.classList.add("chatbot-bubble-highlight");
                setTimeout(
                  () => bubble.classList.remove("chatbot-bubble-highlight"),
                  1800,
                );
              }
            } else if (retry < 10) {
              retry += 1;
              setTimeout(scroll, 60);
            }
          };
          setTimeout(scroll, 80);
        }
      } catch (err) {
        console.error("Lỗi khi tải tin nhắn cũ trong chatbot:", err);
      } finally {
        setLoadingMore(false);
      }
    }
  };

  useEffect(() => {
    openRef.current = open;
  }, [open]);

  useEffect(() => {
    conversationIdRef.current = conversationId;
    if (socketRef.current && conversationId) {
      socketRef.current.emit("conversation:join", conversationId);
    }
  }, [conversationId]);

  // Chỉ tự động cuộn xuống đáy khi có yêu cầu (mới gửi tin nhắn hoặc người dùng đang ở đáy)
  useEffect(() => {
    if (shouldScrollToBottomRef.current || isAtBottomRef.current) {
      messagesEndRef.current?.scrollIntoView({
        behavior: "smooth",
        block: "nearest",
      });
      shouldScrollToBottomRef.current = false;
    }
  }, [messages, isWaitingForAi]);

  // Thêm danh sách tệp vào hàng chờ đính kèm (dùng chung cho chọn tệp và dán Ctrl+V)
  const appendSelectedFiles = (rawFiles) => {
    if (!rawFiles?.length) return;

    const validFiles = [];
    const newPreviews = [];

    for (const file of rawFiles) {
      if (file.size > 50 * 1024 * 1024) {
        alert(`Tệp "${file.name}" vượt quá dung lượng cho phép (50MB)!`);
        continue;
      }
      validFiles.push(file);
      const isImg = file.type.startsWith("image/");
      const isVid = file.type.startsWith("video/");
      const isAud = file.type.startsWith("audio/");
      newPreviews.push({
        file,
        previewUrl: isImg ? URL.createObjectURL(file) : null,
        name: file.name,
        size: file.size,
        type: file.type,
        isImage: isImg,
        isVideo: isVid,
        isAudio: isAud,
      });
    }

    if (validFiles.length > 0) {
      setSelectedFiles((prev) => [...prev, ...validFiles]);
      setFilePreviews((prev) => [...prev, ...newPreviews]);
    }
  };

  // Chọn tệp đính kèm (hỗ trợ nhiều ảnh, video, tệp tin cùng lúc)
  const handleFileChange = (e) => {
    const rawFiles = Array.from(e.target.files || []);
    appendSelectedFiles(rawFiles);

    if (fileInputRef.current) {
      fileInputRef.current.value = "";
    }
  };

  // Dán ảnh trực tiếp từ clipboard (Ctrl+V) vào khung chat
  const handlePaste = (e) => {
    const clipboardData = e.clipboardData;
    if (!clipboardData) return;

    const pastedFiles = [];
    const items = Array.from(clipboardData.items || []);
    for (const item of items) {
      if (item.kind === "file") {
        const file = item.getAsFile();
        if (file) {
          const ext = file.type?.split("/")[1] || "png";
          const namedFile =
            file.name && file.name !== "image.png"
              ? file
              : new File([file], `pasted-image-${Date.now()}.${ext}`, {
                type: file.type || "image/png",
              });
          pastedFiles.push(namedFile);
        }
      }
    }

    if (pastedFiles.length === 0 && clipboardData.files?.length) {
      pastedFiles.push(...Array.from(clipboardData.files));
    }

    if (pastedFiles.length > 0) {
      if (!clipboardData.getData("text/plain")) {
        e.preventDefault();
      }
      appendSelectedFiles(pastedFiles);
    }
  };

  // Hủy một tệp tin đã chọn
  const removeSelectedFileAt = (index) => {
    setFilePreviews((prev) => {
      const target = prev[index];
      if (target?.previewUrl) {
        URL.revokeObjectURL(target.previewUrl);
      }
      return prev.filter((_, i) => i !== index);
    });
    setSelectedFiles((prev) => prev.filter((_, i) => i !== index));
  };

  // Hủy toàn bộ tệp tin đã chọn
  const clearAllSelectedFiles = (revokeUrls = true) => {
    if (revokeUrls) {
      filePreviews.forEach((item) => {
        if (item.previewUrl) URL.revokeObjectURL(item.previewUrl);
      });
    }
    setFilePreviews([]);
    setSelectedFiles([]);
    if (fileInputRef.current) fileInputRef.current.value = "";
  };

  // Giữ lại ảnh preview cục bộ trên tin nhắn từ server để ảnh không bị chớp/tải chậm sau text
  const attachLocalPreviews = (serverMsg, pending) => {
    if (!serverMsg || !pending) return serverMsg;
    const { localFileUrl, localAttachmentUrls } = pending;
    if (!localFileUrl && (!localAttachmentUrls || localAttachmentUrls.length === 0)) {
      return serverMsg;
    }
    const serverAtts = Array.isArray(serverMsg.attachments)
      ? serverMsg.attachments.map((att, idx) => ({
          ...att,
          ...(localAttachmentUrls?.[idx]
            ? { _localUrl: localAttachmentUrls[idx] }
            : {}),
        }))
      : serverMsg.attachments;
    const remoteUrls = [
      serverMsg.file_url,
      ...(Array.isArray(serverMsg.attachments)
        ? serverMsg.attachments.map((a) => a?.file_url)
        : []),
    ].filter((u) => typeof u === "string" && /^https?:\/\//i.test(u));
    remoteUrls.forEach((url) => {
      const img = new Image();
      img.src = url;
    });
    return {
      ...serverMsg,
      ...(localFileUrl ? { _localFileUrl: localFileUrl } : {}),
      ...(serverAtts ? { attachments: serverAtts } : {}),
    };
  };

  // Tải danh sách tin nhắn của khách hàng từ getMyMessages
  const fetchHistory = useCallback(async (isSilent = false) => {
    if (!isLoggedIn() || syncingGuestRef.current) return;
    if (isSilent && (inFlightSendCountRef.current > 0 || pendingAiCountRef.current > 0)) return;
    if (!isSilent) setIsLoadingMessages(true);

    try {
      const res = await getMyMessages({ limit: 24 });
      const data = res?.data?.data;
      if (data) {
        const hasMessages =
          Array.isArray(data.messages) && data.messages.length > 0;
        if (data.pagination) setPagination(data.pagination);
        if (data.conversation_id) {
          setConversationId(data.conversation_id);
          conversationIdRef.current = data.conversation_id;
          if (socketRef.current) {
            socketRef.current.emit("conversation:join", data.conversation_id);
          }
        }
        if (!hasMessages) {
          setConversationStatus("open");
          setHandedOffToStaff(false);
          if (data.conversation_id) {
            try {
              sessionStorage.removeItem(
                getHandoffStorageKey(data.conversation_id),
              );
            } catch {
              // Bỏ qua lỗi sessionStorage
            }
          }
        } else {
          if (data.status) setConversationStatus(data.status);
          if (data.status === "closed") {
            setHandedOffToStaff(false);
            if (data.conversation_id) {
              try {
                sessionStorage.removeItem(
                  getHandoffStorageKey(data.conversation_id),
                );
              } catch {
                // Bỏ qua lỗi sessionStorage
              }
            }
          } else if (data.conversation_id) {
            try {
              if (
                sessionStorage.getItem(
                  getHandoffStorageKey(data.conversation_id),
                ) === "1"
              ) {
                setHandedOffToStaff(true);
              }
            } catch {
              // Bỏ qua lỗi sessionStorage
            }
          }
        }
        if (Array.isArray(data.messages)) {
          setMessages((prev) => {
            if (prev.length === 0) {
              shouldScrollToBottomRef.current = true;
              return data.messages;
            }

            // Kiểm tra xem có tin nhắn mới nào chưa tồn tại trong danh sách không
            const prevIds = new Set(prev.map((m) => String(m.message_id)));
            const hasNewMessages = data.messages.some(
              (m) => m.message_id && !prevIds.has(String(m.message_id)),
            );

            // Kiểm tra xem có tin nhắn nào bị chỉnh sửa nội dung/trạng thái/biểu cảm không
            let hasModified = false;
            if (!hasNewMessages) {
              const prevMap = new Map(
                prev.map((m) => [String(m.message_id), m]),
              );
              for (const m of data.messages) {
                if (!m.message_id) continue;
                const existing = prevMap.get(String(m.message_id));
                if (
                  existing &&
                  (existing.content !== m.content ||
                    existing.status !== m.status ||
                    existing.message_type !== m.message_type ||
                    existing.reply_to?.message_id !== m.reply_to?.message_id ||
                    Number(existing.reaction_summary?.total || 0) !==
                    Number(m.reaction_summary?.total || 0) ||
                    (existing.reactions || []).length !==
                    (m.reactions || []).length ||
                    JSON.stringify(existing.reactions || []) !==
                    JSON.stringify(m.reactions || []))
                ) {
                  hasModified = true;
                  break;
                }
              }
            }

            // Nếu không có tin nhắn mới và không có thay đổi -> giữ nguyên prev để tránh re-render và tránh cuộn
            if (!hasNewMessages && !hasModified) {
              return prev;
            }

            // Chỉ cho phép tự động cuộn nếu có tin nhắn mới VÀ người dùng đang ở đáy
            if (hasNewMessages && isAtBottomRef.current) {
              shouldScrollToBottomRef.current = true;
            }

            const map = new Map();
            prev.forEach((m) => {
              if (m.message_id) map.set(String(m.message_id), m);
            });
            data.messages.forEach((m) => {
              if (!m.message_id) return;
              const key = String(m.message_id);
              const existing = map.get(key);
              map.set(key, {
                ...m,
                ...(existing?._localFileUrl
                  ? { _localFileUrl: existing._localFileUrl }
                  : {}),
                ...(Array.isArray(existing?.attachments) &&
                  existing.attachments.some((a) => a?._localUrl) &&
                  Array.isArray(m.attachments)
                  ? {
                      attachments: m.attachments.map((att, idx) => ({
                        ...att,
                        ...(existing.attachments[idx]?._localUrl
                          ? { _localUrl: existing.attachments[idx]._localUrl }
                          : {}),
                      })),
                    }
                  : {}),
                ...(existing?.products?.length && !m.products?.length
                  ? { products: existing.products }
                  : {}),
                ...(Array.isArray(existing?.quick_replies) &&
                  !Array.isArray(m.quick_replies)
                  ? { quick_replies: existing.quick_replies }
                  : {}),
              });
            });
            return Array.from(map.values()).sort(
              (a, b) =>
                (parseChatDate(a.created_at)?.getTime() || 0) -
                (parseChatDate(b.created_at)?.getTime() || 0),
            );
          });
        }
      }
    } catch (err) {
      console.warn("Chưa thể tải lịch sử tin nhắn:", err);
    } finally {
      setIsLoadingMessages(false);
    }
  }, []);

  // Khi mở cửa sổ chat, tự động tải tin nhắn từ API getMyMessages và cuộn xuống đáy
  useEffect(() => {
    if (open) {
      setUnreadCount(0);
      isAtBottomRef.current = true;
      shouldScrollToBottomRef.current = true;
      setTimeout(() => {
        messagesEndRef.current?.scrollIntoView({
          behavior: "auto",
          block: "nearest",
        });
      }, 50);
      fetchHistory(false);
    }
  }, [open, fetchHistory]);

  // Tự động tải lại tin nhắn định kỳ mỗi 3.5s khi đang mở khung chat để nhận ngay tin nhắn mới từ admin
  useEffect(() => {
    if (!open || !loggedIn) return;
    const interval = setInterval(() => {
      fetchHistory(true);
    }, 3500);
    return () => clearInterval(interval);
  }, [open, loggedIn, fetchHistory]);

  // Lắng nghe cập nhật realtime qua Socket.IO
  useEffect(() => {
    if (!loggedIn) return;
    let socket = null;
    try {
      socket = createChatSocket();
      socketRef.current = socket;
      if (socket) {
        if (conversationIdRef.current) {
          socket.emit("conversation:join", conversationIdRef.current);
        }

        socket.on("connect", () => {
          if (conversationIdRef.current) {
            socket.emit("conversation:join", conversationIdRef.current);
          }
        });

        // Nhận tin nhắn mới từ admin / nhân viên theo thời gian thực
        socket.on("message:new", (newMsg) => {
          if (!newMsg) return;
          setMessages((prev) => {
            if (
              prev.some(
                (m) => String(m.message_id) === String(newMsg.message_id),
              )
            ) {
              return prev;
            }
            if (isAtBottomRef.current) {
              shouldScrollToBottomRef.current = true;
            }
            const isOwnCustomerMsg =
              newMsg.sender_type !== "ai" &&
              newMsg.sender_role !== "ai" &&
              newMsg.sender_role !== "staff" &&
              newMsg.sender_role !== "admin" &&
              (newMsg.sender_role === "customer" || newMsg.role === "user");
            if (isOwnCustomerMsg && pendingOptimisticQueueRef.current.length > 0) {
              const pendingIdx = pendingOptimisticQueueRef.current.findIndex(
                (item) =>
                  prev.some((m) => String(m.message_id) === String(item.tempId)),
              );
              if (pendingIdx !== -1) {
                const pending = pendingOptimisticQueueRef.current[pendingIdx];
                pendingOptimisticQueueRef.current.splice(pendingIdx, 1);
                const enriched = attachLocalPreviews(newMsg, pending);
                return prev.map((m) =>
                  String(m.message_id) === String(pending.tempId)
                    ? enriched
                    : m,
                );
              }
            }
            return [...prev, newMsg];
          });

          // Tăng huy hiệu tin nhắn mới nếu đang đóng cửa sổ chat
          if (
            !openRef.current &&
            (newMsg.sender_role === "staff" || newMsg.sender_role === "admin")
          ) {
            setUnreadCount((c) => c + 1);
          }
        });

        // Cập nhật trạng thái hội thoại hoặc khi có tin nhắn mới từ admin
        socket.on("conversation:update", (payload) => {
          if (payload?.conversation_id) {
            conversationIdRef.current = payload.conversation_id;
            setConversationId(payload.conversation_id);
            socket.emit("conversation:join", payload.conversation_id);
          }
          if (payload?.status === "closed") {
            setHandedOffToStaff(false);
            const targetConvId =
              payload?.conversation_id || conversationIdRef.current;
            if (targetConvId) {
              try {
                sessionStorage.removeItem(getHandoffStorageKey(targetConvId));
              } catch {
                // Bỏ qua lỗi sessionStorage
              }
            }
          }
          fetchHistory(true);
        });

        // Nhận sự kiện reaction tin nhắn realtime
        socket.on("message:reaction", (payload) => {
          if (!payload?.message_id) return;
          setMessages((prev) => {
            if (!prev) return prev;
            let found = false;
            const updated = prev.map((m) => {
              if (String(m.message_id) === String(payload.message_id)) {
                found = true;
                return {
                  ...m,
                  reactions: payload.reactions || [],
                  reaction_summary: payload.summary || {
                    total: (payload.reactions || []).length,
                  },
                };
              }
              return m;
            });
            return found ? updated : prev;
          });
        });
      }
    } catch (err) {
      console.warn("Lỗi socket chatbot:", err);
    }

    return () => {
      if (socket) {
        socket.off("connect");
        socket.off("message:new");
        socket.off("conversation:update");
        socket.off("message:reaction");
        socket.disconnect();
      }
      socketRef.current = null;
    };
  }, [loggedIn, currentAccountId, fetchHistory]);

  // Khi người dùng đăng nhập thành công: đồng bộ tin nhắn localStorage vào DB và chuyển sang chế độ nhân viên nếu có handoff
  useEffect(() => {
    if (!loggedIn) {
      setConversationId(null);
      conversationIdRef.current = null;
      setConversationStatus("open");
      setHandedOffToStaff(false);
      setPagination(null);
      setMessages(loadGuestMessages());
      return;
    }

    const guestMessages = loadGuestMessages();
    let hasPendingHandoff = false;
    try {
      hasPendingHandoff =
        localStorage.getItem(GUEST_PENDING_HANDOFF_KEY) === "1" ||
        guestMessages.some((m) => m.requiresLogin);
    } catch {
      hasPendingHandoff = guestMessages.some((m) => m.requiresLogin);
    }

    if (
      ["customer", "admin", "staff"].includes(currentUserRole) &&
      hasPendingHandoff &&
      guestMessages.length > 0 &&
      !syncingGuestRef.current
    ) {
      const payloadMessages = guestMessages
        .filter((m) => !m.isError)
        .map((m) => {
          const isAi =
            m.sender_role === "ai" ||
            m.sender_type === "ai" ||
            m.role === "bot";
          const rawAttachments = Array.isArray(m.attachments)
            ? m.attachments
            : [];
          const normalizedAttachments =
            rawAttachments.length > 0
              ? rawAttachments
                .filter((att) => att?.file_url)
                .map((att) => ({
                  file_url: att.file_url,
                  file_name: att.file_name || null,
                  file_size:
                    att.file_size != null ? Number(att.file_size) : null,
                  file_type: att.file_type || null,
                }))
              : m.file_url
                ? [
                  {
                    file_url: m.file_url,
                    file_name: m.file_name || null,
                    file_size:
                      m.file_size != null ? Number(m.file_size) : null,
                    file_type: m.file_type || null,
                  },
                ]
                : [];
          return {
            guest_message_id: m.message_id || null,
            sender_type: isAi ? "ai" : "user",
            styling_metadata: isAi ? stylingMetadata(m) : undefined,
            content: String(m.content || m.text || "").slice(0, 2000),
            created_at: m.created_at || new Date().toISOString(),
            reply_to_guest_message_id: m.reply_to_message_id || null,
            reply_product:
              m.reply_product ||
              m.reply_to?.reply_product ||
              m.reply_to?._replyProduct ||
              null,
            attachments: normalizedAttachments,
          };
        })
        .filter((m) => m.content.trim().length > 0 || m.attachments.length > 0);

      if (payloadMessages.length > 0) {
        syncingGuestRef.current = true;
        (async () => {
          try {
            const res = await syncGuestMessages({
              messages: payloadMessages,
              handoff_to_staff: true,
            });
            const data = res?.data?.data;
            const syncedConv = data?.conversation;
            const syncedMsgs = Array.isArray(data?.messages)
              ? data.messages
              : [];

            try {
              localStorage.removeItem(GUEST_CHAT_STORAGE_KEY);
              localStorage.removeItem(GUEST_PENDING_HANDOFF_KEY);
            } catch {
              // Bỏ qua lỗi localStorage
            }

            if (syncedConv?.conversation_id) {
              setConversationId(syncedConv.conversation_id);
              conversationIdRef.current = syncedConv.conversation_id;
              setConversationStatus(syncedConv.status || "pending");
              if (socketRef.current) {
                socketRef.current.emit(
                  "conversation:join",
                  syncedConv.conversation_id,
                );
              }
              try {
                sessionStorage.setItem(
                  getHandoffStorageKey(syncedConv.conversation_id),
                  "1",
                );
              } catch {
                // Bỏ qua lỗi sessionStorage
              }
            }

            setHandedOffToStaff(true);
            shouldScrollToBottomRef.current = true;
            isAtBottomRef.current = true;
            setMessages(syncedMsgs);
            setOpen(true);
          } catch (err) {
            console.warn("Không thể đồng bộ tin nhắn khách vãng lai:", err);
          } finally {
            syncingGuestRef.current = false;
            fetchHistory(true);
          }
        })();
        return;
      }
    }

    setMessages((prev) => {
      const hasGuestOnly = prev.some((m) =>
        /^(?:guest-|ai-bot-|ai-handoff-|ai-retry-)/.test(
          String(m.message_id || ""),
        ),
      );
      return hasGuestOnly ? [] : prev;
    });
    if (openRef.current) {
      fetchHistory(false);
    }
  }, [loggedIn, currentAccountId, currentUserRole, fetchHistory]);

  // Tải thêm tin nhắn cũ hơn
  const handleLoadMore = async () => {
    const cursor = pagination?.next_cursor || pagination?.oldest_message_id;
    if (!cursor || loadingMore) return;
    setLoadingMore(true);
    shouldScrollToBottomRef.current = false;
    isAtBottomRef.current = false;

    const container = messagesContainerRef.current;
    const oldScrollHeight = container ? container.scrollHeight : 0;
    const oldScrollTop = container ? container.scrollTop : 0;

    try {
      const res = await getMyMessages({ before: cursor, limit: 10 });
      const data = res?.data?.data;
      if (data?.messages) {
        setMessages((prev) => [...data.messages, ...prev]);
        setPagination(data.pagination || null);

        // Giữ nguyên vị trí cuộn thị giác sau khi tải thêm tin cũ vào đầu danh sách
        requestAnimationFrame(() => {
          if (container) {
            const newScrollHeight = container.scrollHeight;
            container.scrollTop =
              oldScrollTop + (newScrollHeight - oldScrollHeight);
          }
        });
      }
    } catch (err) {
      console.error("Lỗi khi tải thêm tin nhắn cũ:", err);
    } finally {
      setLoadingMore(false);
    }
  };

  // Thả / Đổi / Gỡ biểu cảm tin nhắn (Reaction)
  const handleReactToMessage = async (messageId, reactionEmoji) => {
    if (!messageId || !reactionEmoji) return;
    const currentIdStr = String(currentAccountId || "");
    const prevMessages = messages;

    // Optimistic Update
    setMessages((prev) => {
      if (!prev) return prev;
      return prev.map((m) => {
        if (String(m.message_id) !== String(messageId)) return m;

        const currentReactions = Array.isArray(m.reactions)
          ? [...m.reactions]
          : [];
        const existingIdx = currentReactions.findIndex(
          (r) => String(r.account_id) === currentIdStr,
        );

        if (existingIdx >= 0) {
          if (currentReactions[existingIdx].reaction === reactionEmoji) {
            currentReactions.splice(existingIdx, 1);
          } else {
            currentReactions[existingIdx] = {
              ...currentReactions[existingIdx],
              reaction: reactionEmoji,
            };
          }
        } else {
          currentReactions.push({
            reaction_id: `temp-${Date.now()}`,
            message_id: messageId,
            account_id: currentIdStr,
            reaction: reactionEmoji,
            created_at: new Date().toISOString(),
          });
        }

        const counts = {};
        currentReactions.forEach((r) => {
          if (r.reaction) counts[r.reaction] = (counts[r.reaction] || 0) + 1;
        });

        return {
          ...m,
          reactions: currentReactions,
          reaction_summary: {
            total: currentReactions.length,
            ...counts,
          },
        };
      });
    });

    if (!isLoggedIn() || String(messageId).startsWith("ai-")) {
      return;
    }

    try {
      const res = await reactToMessage(messageId, reactionEmoji);
      const resData = res?.data?.data;
      if (resData) {
        setMessages((prev) => {
          if (!prev) return prev;
          return prev.map((m) => {
            if (String(m.message_id) === String(messageId)) {
              return {
                ...m,
                reactions: resData.reactions || m.reactions,
                reaction_summary: resData.summary || m.reaction_summary,
              };
            }
            return m;
          });
        });
      }
    } catch (err) {
      console.error("Lỗi khi thả biểu cảm:", err);
      setMessages(prevMessages);
      toast.error(
        err?.response?.data?.message || "Không thể thả biểu cảm tin nhắn!",
      );
    }
  };

  const handleReactToProductCard = (cardKey, reactionEmoji) => {
    if (!cardKey || !reactionEmoji) return;
    setCardReactions((prev) => {
      const current = prev[cardKey];
      if (current === reactionEmoji) {
        const next = { ...prev };
        delete next[cardKey];
        return next;
      }
      return { ...prev, [cardKey]: reactionEmoji };
    });
  };

  const handleRemoveProductCardReaction = (cardKey) => {
    if (!cardKey) return;
    setCardReactions((prev) => {
      if (!(cardKey in prev)) return prev;
      const next = { ...prev };
      delete next[cardKey];
      return next;
    });
  };

  const handleRemoveReaction = async (messageId) => {
    if (!messageId) return;
    const currentIdStr = String(currentAccountId || "");
    const prevMessages = messages;

    setMessages((prev) => {
      if (!prev) return prev;
      return prev.map((m) => {
        if (String(m.message_id) !== String(messageId)) return m;
        const currentReactions = (m.reactions || []).filter(
          (r) => String(r.account_id) !== currentIdStr,
        );
        const counts = {};
        currentReactions.forEach((r) => {
          if (r.reaction) counts[r.reaction] = (counts[r.reaction] || 0) + 1;
        });
        return {
          ...m,
          reactions: currentReactions,
          reaction_summary: {
            total: currentReactions.length,
            ...counts,
          },
        };
      });
    });

    if (!isLoggedIn() || String(messageId).startsWith("ai-")) {
      return;
    }

    try {
      const res = await removeReaction(messageId);
      const resData = res?.data?.data;
      if (resData) {
        setMessages((prev) => {
          if (!prev) return prev;
          return prev.map((m) => {
            if (String(m.message_id) === String(messageId)) {
              return {
                ...m,
                reactions: resData.reactions || m.reactions,
                reaction_summary: resData.summary || m.reaction_summary,
              };
            }
            return m;
          });
        });
      }
    } catch (err) {
      console.error("Lỗi khi gỡ biểu cảm:", err);
      setMessages(prevMessages);
      toast.error(err?.response?.data?.message || "Không thể gỡ biểu cảm!");
    }
  };

  // Gửi tin nhắn trong 1 cuộc trò chuyện duy nhất: mặc định AI trả lời, nếu AI lỗi/không xử lý được sẽ chuyển sang nhân viên
  const send = async (overrideText) => {
    const isOverride = typeof overrideText === "string";
    const text = (isOverride ? overrideText : message).trim();
    if (!text && (isOverride || selectedFiles.length === 0)) return;
    const filesToSend = isOverride ? [] : [...selectedFiles];
    const previewsToSend = isOverride ? [] : [...filePreviews];
    const replying = replyingTo;
    const replyProductObj = extractReplyProduct(replying);
    const replyProductPayload = replyProductObj
      ? {
          id: replyProductObj.product_id,
          product_id: replyProductObj.product_id,
          product_name: replyProductObj.product_name,
          image_url: replyProductObj.image_url,
          original_price: replyProductObj.original_price,
          discount_price: replyProductObj.discount_price,
        }
      : null;

    const isReplyingToStaff =
      replying?.sender_role === "staff" || replying?.sender_role === "admin";
    const isStaffHandling =
      messages.length > 0 &&
      (conversationStatus === "processing" ||
        conversationStatus === "active" ||
        handedOffToStaff);
    const isAllImages =
      filesToSend.length > 0 &&
      filesToSend.every((f) => f.type?.startsWith("image/"));
    const shouldUseAi =
      !isStaffHandling &&
      !isReplyingToStaff &&
      (filesToSend.length === 0 || isAllImages);

    const hasFiles = filesToSend.length > 0;
    const nextSeq = () => ++localMsgSeqRef.current;
    const tempId = `client-${Date.now()}-${nextSeq()}`;
    const isUserLoggedIn = isLoggedIn();
    let localPreviewMeta = null;

    if (!isUserLoggedIn && !shouldUseAi) {
      setMessages((prev) => [
        ...prev,
        {
          message_id: `err-${Date.now()}-${nextSeq()}`,
          role: "bot",
          sender_role: "ai",
          content:
            "Bạn vui lòng đăng nhập để kết nối với nhân viên hỗ trợ nhé!",
          text: "Bạn vui lòng đăng nhập để kết nối với nhân viên hỗ trợ nhé!",
          isError: true,
          created_at: new Date().toISOString(),
        },
      ]);
      return;
    }

    const startAiWait = () => {
      pendingAiCountRef.current += 1;
      setPendingAiCount((c) => c + 1);
    };
    const endAiWait = () => {
      pendingAiCountRef.current = Math.max(0, pendingAiCountRef.current - 1);
      setPendingAiCount((c) => Math.max(0, c - 1));
    };
    const removePendingOptimistic = (id) => {
      pendingOptimisticQueueRef.current =
        pendingOptimisticQueueRef.current.filter((item) => item.tempId !== id);
    };

    inFlightSendCountRef.current += 1;
    let aiWaitStarted = false;
    shouldScrollToBottomRef.current = true;
    isAtBottomRef.current = true;
    setShowScrollBottom(false);

    // Với người dùng đã đăng nhập: hiển thị ngay tin nhắn (ảnh + text cùng lúc) không chờ mã hóa hay upload
    if (isUserLoggedIn) {
      const localAttachmentUrls = hasFiles
        ? previewsToSend.map((p) => p.previewUrl || null)
        : [];
      const blobUrlsToKeep = localAttachmentUrls.filter(Boolean);
      if (blobUrlsToKeep.length > 0) {
        optimisticBlobUrlsRef.current.push(...blobUrlsToKeep);
      }
      const optimisticAttachments = hasFiles
        ? previewsToSend.map((p, idx) => ({
            attachment_id: `${tempId}-att-${idx}`,
            file_url: p.previewUrl || "",
            _localUrl: p.previewUrl || null,
            file_name: p.name || `file-${idx + 1}`,
            file_size: p.size || 0,
            file_type: p.type || "",
          }))
        : [];
      const optimisticFileUrl = optimisticAttachments[0]?.file_url || null;
      const optimisticMessageType = hasFiles
        ? filesToSend.length > 1
          ? "attachment"
          : previewsToSend[0]?.isImage
            ? "image"
            : previewsToSend[0]?.isVideo
              ? "video"
              : previewsToSend[0]?.isAudio
                ? "audio"
                : "file"
        : "text";
      const optimisticMsg = {
        message_id: tempId,
        role: "user",
        sender_role: "customer",
        content:
          text ||
          (hasFiles
            ? previewsToSend[0]?.isImage
              ? "[Hình ảnh]"
              : previewsToSend[0]?.isVideo
                ? "[Video]"
                : "[Tệp đính kèm]"
            : ""),
        text: text || "",
        file_url: optimisticFileUrl,
        _localFileUrl: previewsToSend[0]?.previewUrl || null,
        file_name: previewsToSend[0]?.name || null,
        file_size: previewsToSend[0]?.size || null,
        file_type: previewsToSend[0]?.type || null,
        message_type: optimisticMessageType,
        attachments: optimisticAttachments,
        reply_to_message_id: replying?.message_id || null,
        reply_product: replyProductPayload,
        reply_to: replying
          ? replyProductPayload
            ? { ...replying, reply_product: replyProductPayload }
            : replying
          : null,
        created_at: new Date().toISOString(),
      };
      localPreviewMeta = {
        tempId,
        localFileUrl: previewsToSend[0]?.previewUrl || null,
        localAttachmentUrls,
      };
      pendingOptimisticQueueRef.current.push(localPreviewMeta);
      setMessages((prev) => [...prev, optimisticMsg]);
      if (!isOverride) {
        setMessage("");
        clearAllSelectedFiles(!hasFiles);
      }
      setReplyingTo(null);
      if (shouldUseAi) {
        startAiWait();
        aiWaitStarted = true;
      }
    } else {
      if (!isOverride) {
        setMessage("");
        clearAllSelectedFiles(false);
      }
      setReplyingTo(null);
    }

    let encodedImages = [];
    if (shouldUseAi && isAllImages) {
      try {
        encodedImages = await Promise.all(
          filesToSend.slice(0, 4).map((f) => readImageForAi(f)),
        );
      } catch (err) {
        console.warn("Không thể mã hóa ảnh cho AI:", err);
      }
    }
    let aiImagesPayload = encodedImages
      .filter((img) => img.data)
      .map(({ data, mime_type }) => ({ data, mime_type }));
    if (!aiImagesPayload.length && /^(Tìm mẫu tương tự|Phối đồ với trang phục trong ảnh)$/.test(text)) {
      aiImagesPayload = pendingAiImagesRef.current;
    }
    pendingAiImagesRef.current = !text && aiImagesPayload.length ? aiImagesPayload : [];

    // Khách chưa đăng nhập: vẫn cho chat với AI; nếu cần chuyển nhân viên mới nhắc đăng nhập
    if (!isUserLoggedIn) {
      const guestHasFiles = filesToSend.length > 0;
      const guestUserMsg = {
        message_id: `guest-user-${Date.now()}-${nextSeq()}`,
        role: "user",
        sender_role: "customer",
        content: text || (guestHasFiles ? "[Hình ảnh]" : ""),
        text: text || (guestHasFiles ? "[Hình ảnh]" : ""),
        file_url: encodedImages[0]?.dataUrl || null,
        file_name: previewsToSend[0]?.name || null,
        file_size: previewsToSend[0]?.size || null,
        file_type: previewsToSend[0]?.type || null,
        message_type: guestHasFiles
          ? filesToSend.length > 1
            ? "attachment"
            : "image"
          : "text",
        attachments: encodedImages.map((img, idx) => ({
          attachment_id: `guest-att-${idx}-${Date.now()}-${nextSeq()}`,
          file_url: img.dataUrl,
          file_name: previewsToSend[idx]?.name || `image-${idx + 1}.jpg`,
          file_size: previewsToSend[idx]?.size || 0,
          file_type: img.mime_type,
        })),
        reply_to_message_id: replying?.message_id || null,
        reply_product: replyProductPayload,
        reply_to: replying
          ? replyProductPayload
            ? { ...replying, reply_product: replyProductPayload }
            : replying
          : null,
        created_at: new Date().toISOString(),
      };
      const historyPayload = (messagesRef.current || messages)
        .filter((m) => !m.isError)
        .slice(-24)
        .map((m) => ({
          role:
            m.sender_role === "customer" || m.role === "user"
              ? "user"
              : "assistant",
          text: m.content || m.text || "",
        }))
        .filter((m) => m.text);

      shouldScrollToBottomRef.current = true;
      isAtBottomRef.current = true;
      setShowScrollBottom(false);
      setMessages((prev) => [...prev, guestUserMsg]);
      previewsToSend.forEach((item) => {
        if (item.previewUrl) URL.revokeObjectURL(item.previewUrl);
      });
      startAiWait();

      try {
        const guestAiText = replying?._replyProduct
          ? `[Về sản phẩm: ${replying._replyProduct.product_name}] ${text}`
          : replying?.content
            ? `[Trả lời tin nhắn: "${String(replying.content).slice(0, 120)}"] ${text}`
            : text;
        const aiRes = await sendMessageToBot({
          session_id: guestStylingSessionRef.current,
          anchor_product_id: replying?._replyProduct?.product_id || window.location.pathname.match(/^\/san-pham\/([^/]+)$/)?.[1],
          styling_state: latestStylingState(messagesRef.current, guestStylingSessionRef.current),
          message: guestAiText,
          images: aiImagesPayload,
          history: historyPayload,
          top_k: 5,
        });
        const botData = aiRes?.data || aiRes || {};
        const botProducts = Array.isArray(botData.products)
          ? botData.products
          : [];
        if (botData.handoff_to_staff) {
          try {
            localStorage.setItem(GUEST_PENDING_HANDOFF_KEY, "1");
          } catch {
            // Bỏ qua lỗi localStorage
          }
          const guestHandoffText =
            botData.reply ||
            "Dạ vâng ạ! Để nhân viên Selene kết nối trực tiếp và hỗ trợ lên đơn nhanh nhất cho bạn, bạn vui lòng đăng nhập tài khoản nhé! ✨";
          setMessages((prev) => [
            ...prev,
            {
              message_id: `ai-handoff-${Date.now()}-${nextSeq()}`,
              role: "bot",
              sender_role: "ai",
              content: guestHandoffText,
              text: guestHandoffText,
              requiresLogin: true,
              products: [],
              quick_replies: [],
              created_at: new Date().toISOString(),
            },
          ]);
        } else if (!botData.reply && botProducts.length === 0) {
          setHandedOffToStaff(true);
          try {
            localStorage.setItem(GUEST_PENDING_HANDOFF_KEY, "1");
          } catch {
            // Bỏ qua lỗi localStorage
          }
          const handoffText =
            "Mình chưa tìm thấy thông tin phù hợp cho yêu cầu này. Bạn vui lòng đăng nhập để mình chuyển cuộc trò chuyện sang nhân viên hỗ trợ Selene nhé!";
          setMessages((prev) => [
            ...prev,
            {
              message_id: `ai-handoff-${Date.now()}-${nextSeq()}`,
              role: "bot",
              sender_role: "ai",
              content: handoffText,
              text: handoffText,
              requiresLogin: true,
              created_at: new Date().toISOString(),
            },
          ]);
        } else {
          setMessages((prev) => [
            ...prev,
            {
              message_id: `ai-bot-${Date.now()}-${nextSeq()}`,
              role: "bot",
              sender_role: "ai",
              content:
                botData.reply ||
                "Selene tìm thấy một số sản phẩm phù hợp cho bạn:",
              text:
                botData.reply ||
                "Selene tìm thấy một số sản phẩm phù hợp cho bạn:",
              products: botProducts,
              outfits: botData.outfits || [],
              styling_state: botData.styling_state || null,
              quick_replies: Array.isArray(botData.quick_replies) ? botData.quick_replies : [],
              created_at: new Date().toISOString(),
            },
          ]);
        }
      } catch {
        const retryText =
          "Trợ lý AI đang phản hồi hơi chậm hoặc gián đoạn kết nối. Bạn thử gửi lại câu hỏi giúp mình nhé!";
        setMessages((prev) => [
          ...prev,
          {
            message_id: `ai-retry-${Date.now()}-${nextSeq()}`,
            role: "bot",
            sender_role: "ai",
            content: retryText,
            text: retryText,
            isError: true,
            created_at: new Date().toISOString(),
          },
        ]);
      } finally {
        endAiWait();
        inFlightSendCountRef.current = Math.max(
          0,
          inFlightSendCountRef.current - 1,
        );
      }
      return;
    }

    try {
      const prevQueue = userSendQueueRef.current;
      let releaseQueue;
      userSendQueueRef.current = new Promise((resolve) => {
        releaseQueue = resolve;
      });
      await prevQueue;

      let res;
      let resData;
      let activeConvId;
      try {
        if (replying?.message_id) {
          if (hasFiles) {
            const formData = new FormData();
            filesToSend.forEach((f) => formData.append("files", f));
            if (text) formData.append("content", text);
            formData.append("reply_to_message_id", replying.message_id);
            if (replyProductPayload) {
              formData.append("reply_product", JSON.stringify(replyProductPayload));
            }
            if (conversationIdRef.current) {
              formData.append("conversation_id", conversationIdRef.current);
            }
            res = await replyMessage(replying.message_id, formData);
          } else {
            res = await replyMessage(replying.message_id, {
              content: text,
              conversation_id: conversationIdRef.current || undefined,
              ...(replyProductPayload ? { reply_product: replyProductPayload } : {}),
            });
          }
        } else if (hasFiles) {
          const formData = new FormData();
          filesToSend.forEach((f) => formData.append("files", f));
          if (text) formData.append("content", text);
          if (conversationIdRef.current) {
            formData.append("conversation_id", conversationIdRef.current);
          }
          res = await sendAttachmentMessage(formData);
        } else {
          try {
            res = await sendTextMessage({
              content: text,
              conversation_id: conversationIdRef.current || undefined,
            });
          } catch (chatErr) {
            if (!shouldUseAi) {
              throw chatErr;
            }
            console.warn(
              "chat-service unavailable, falling back to direct AI:",
              chatErr,
            );
            res = null;
          }
        }

        resData = res?.data?.data;
        if (resData?.message) {
          const enrichedServerMsg = attachLocalPreviews(
            resData.message,
            localPreviewMeta,
          );
          removePendingOptimistic(tempId);
          setMessages((prev) => {
            const alreadyExists = prev.some(
              (m) =>
                String(m.message_id) === String(enrichedServerMsg.message_id),
            );
            if (alreadyExists) {
              return prev.filter((m) => m.message_id !== tempId);
            }
            const hasTemp = prev.some((m) => m.message_id === tempId);
            if (hasTemp) {
              return prev.map((m) =>
                m.message_id === tempId ? enrichedServerMsg : m,
              );
            }
            return [...prev, enrichedServerMsg];
          });
        }

        activeConvId =
          resData?.conversation?.conversation_id || conversationIdRef.current;

        if (resData?.conversation?.conversation_id) {
          const newConvId = resData.conversation.conversation_id;
          setConversationId(newConvId);
          conversationIdRef.current = newConvId;
          if (socketRef.current) {
            socketRef.current.emit("conversation:join", newConvId);
          }
        }

        if (resData?.conversation?.status) {
          setConversationStatus(resData.conversation.status);
        }
      } finally {
        releaseQueue();
      }

      // Mặc định AI trả lời trong cùng cuộc trò chuyện; nếu AI lỗi hoặc không xử lý được thì chuyển sang nhân viên
      if (shouldUseAi) {
        const savedUserMsgId = resData?.message?.message_id
          ? String(resData.message.message_id)
          : null;
        const historyPayload = (messagesRef.current || messages)
          .filter(
            (m) =>
              !m.isError &&
              String(m.message_id) !== String(tempId) &&
              (!savedUserMsgId || String(m.message_id) !== savedUserMsgId),
          )
          .slice(-24)
          .map((m) => ({
            role:
              m.sender_type !== "ai" &&
                m.sender_role !== "ai" &&
                m.role !== "bot" &&
                (m.sender_role === "customer" || m.role === "user")
                ? "user"
                : "assistant",
            text: m.content || m.text || "",
          }))
          .filter((m) => m.text);

        let replyText = "";
        let replyProducts = [];
        let replyQuickReplies = [];
        let replyOutfits = [];
        let replyStylingState = null;
        let shouldHandoff = false;

        try {
          const aiMessageText = replying?._replyProduct
            ? `[Về sản phẩm: ${replying._replyProduct.product_name}] ${text}`
            : replying?.content
              ? `[Trả lời tin nhắn: "${String(replying.content).slice(0, 120)}"] ${text}`
              : text;
          const aiRes = await sendMessageToBot({
            anchor_product_id: replying?._replyProduct?.product_id || window.location.pathname.match(/^\/san-pham\/([^/]+)$/)?.[1],
            styling_state: latestStylingState(messagesRef.current, activeConvId),
            message: aiMessageText,
            images: aiImagesPayload,
            history: historyPayload,
            top_k: 5,
            user_id: currentAccountId || undefined,
            session_id: activeConvId,
          });
          const botData = aiRes?.data || aiRes || {};
          const botProducts = Array.isArray(botData.products)
            ? botData.products
            : [];
          if (botData.handoff_to_staff) {
            shouldHandoff = true;
            replyText =
              botData.reply ||
              "Dạ vâng ạ! Mình xin phép chuyển cuộc trò chuyện sang cho nhân viên hỗ trợ Selene để lên đơn ngay cho bạn nhé!";
            replyProducts = [];
            replyQuickReplies = [];
          } else if (!botData.reply && botProducts.length === 0) {
            shouldHandoff = true;
            replyText =
              "Trợ lý AI chưa thể xử lý đầy đủ yêu cầu này. Mình xin phép chuyển cuộc trò chuyện sang cho nhân viên hỗ trợ Selene để tư vấn chi tiết hơn cho bạn nhé!";
          } else {
            replyText =
              botData.reply ||
              "Selene tìm thấy một số sản phẩm phù hợp cho bạn:";
            replyProducts = botProducts;
            replyOutfits = botData.outfits || [];
            replyStylingState = botData.styling_state || null;
            replyQuickReplies = Array.isArray(botData.quick_replies) ? botData.quick_replies : [];
          }
        } catch (aiErr) {
          console.warn("AI Service error:", aiErr);
          replyText =
            "Trợ lý AI đang phản hồi hơi chậm hoặc gián đoạn kết nối. Bạn thử gửi lại câu hỏi giúp mình nhé!";
        }

        if (shouldHandoff) {
          setHandedOffToStaff(true);
          if (activeConvId) {
            try {
              sessionStorage.setItem(getHandoffStorageKey(activeConvId), "1");
            } catch {
              // Bỏ qua lỗi sessionStorage
            }
          }
          if (!replyText) {
            replyText =
              "Trợ lý AI chưa thể xử lý đầy đủ yêu cầu này. Mình xin phép chuyển cuộc trò chuyện sang cho nhân viên hỗ trợ Selene để tư vấn chi tiết hơn cho bạn nhé!";
          }
        }

        if (activeConvId) {
          try {
            const aiSavedRes = await sendTextMessage({
              content: replyText,
              conversation_id: activeConvId,
              sender_type: "ai",
              styling_metadata: stylingMetadata({ outfits: replyOutfits, products: replyProducts, styling_state: replyStylingState, quick_replies: replyQuickReplies }),
            });
            const savedAiMsg = aiSavedRes?.data?.data?.message;
            if (savedAiMsg) {
              const enrichedAiMsg = {
                ...savedAiMsg,
                sender_role: "ai",
                sender_type: "ai",
                products: replyProducts,
                outfits: replyOutfits,
                styling_state: replyStylingState,
                quick_replies: replyQuickReplies,
              };
              setMessages((prev) => {
                const filtered = prev.filter(
                  (m) => String(m.message_id) !== String(savedAiMsg.message_id),
                );
                return [...filtered, enrichedAiMsg];
              });
              return;
            }
          } catch {
            // Fallback hiển thị local nếu chat-service chưa bật
          }
        }

        setMessages((prev) => [
          ...prev,
          {
            message_id: `ai-local-${Date.now()}-${nextSeq()}`,
            role: "bot",
            sender_role: "ai",
            content: replyText,
            text: replyText,
            products: replyProducts,
            outfits: replyOutfits,
            styling_state: replyStylingState,
            quick_replies: replyQuickReplies,
            created_at: new Date().toISOString(),
          },
        ]);
      }
    } catch (err) {
      console.error("Lỗi khi gửi tin nhắn:", err);
      removePendingOptimistic(tempId);
      setMessages((prev) => {
        const filtered = prev.filter((m) => m.message_id !== tempId);
        return [
          ...filtered,
          {
            message_id: `err-${Date.now()}-${nextSeq()}`,
            role: "bot",
            sender_role: "ai",
            content:
              err?.response?.data?.message ||
              "Có lỗi xảy ra khi gửi tin nhắn, bạn thử lại nhé...",
            text:
              err?.response?.data?.message ||
              "Có lỗi xảy ra khi gửi tin nhắn, bạn thử lại nhé...",
            isError: true,
            created_at: new Date().toISOString(),
          },
        ];
      });
    } finally {
      removePendingOptimistic(tempId);
      if (aiWaitStarted) {
        endAiWait();
      }
      inFlightSendCountRef.current = Math.max(
        0,
        inFlightSendCountRef.current - 1,
      );
    }
  };

  // Bật hoặc đóng cửa sổ mà vẫn giữ nội dung hội thoại hiện tại.
  const toggleChat = () => {
    setOpen((prev) => !prev);
  };

  return (
    <div className="selene-chatbot">
      <button
        type="button"
        className={`chatbot-fab ${open ? "open" : ""}`}
        onClick={toggleChat}
        aria-label={open ? "Đóng chatbot" : "Mở chatbot"}
        aria-expanded={open}
        aria-controls="selene-chatbot-window"
      >
        <span className="fab-icon">
          {open ? (
            <i className="bi bi-x"></i>
          ) : (
            <img src={CHATBOT_ICON} alt="" />
          )}
        </span>
        {unreadCount > 0 && !open && (
          <span className="fab-badge">
            {unreadCount > 9 ? "9+" : unreadCount}
          </span>
        )}
      </button>

      {open && (
        <div
          className="chatbot-window"
          id="selene-chatbot-window"
          role="region"
          aria-label="Trợ lý ảo Selene"
        >
          <div className="chatbot-header">
            <div className="header-left">
              <div className="avatar-online">
                <img src={BOT_AVATAR} alt="" />
              </div>
              <div className="header-info">
                <h5 className="fw-semibold mb-0">Trợ lý ảo Selene</h5>
                <span className="status">
                  {messages.length === 0
                    ? "Trợ lý AI • Online"
                    : conversationStatus === "processing" ||
                        conversationStatus === "active"
                      ? "Nhân viên đang hỗ trợ"
                      : handedOffToStaff || conversationStatus === "waiting"
                        ? "Đang chờ nhân viên"
                        : "Trợ lý AI • Online"}
                </span>
              </div>
            </div>
            <div className="header-actions">
              <button
                type="button"
                className="refresh-btn"
                onClick={() => fetchHistory(false)}
                disabled={isLoadingMessages}
                title="Tải lại tin nhắn"
              >
                <i
                  className={`bi bi-arrow-clockwise${isLoadingMessages ? " spin" : ""}`}
                />
              </button>
              <button
                type="button"
                className="close-btn"
                onClick={() => setOpen(false)}
                aria-label="Đóng chatbot"
              >
                <i className="bi bi-x"></i>
              </button>
            </div>
          </div>

          <div
            ref={messagesContainerRef}
            onScroll={handleScroll}
            className="chatbot-messages"
            role="log"
            aria-live="polite"
            aria-relevant="additions"
          >
            {pagination?.has_more && (
              <button
                type="button"
                className="btn-load-more"
                onClick={handleLoadMore}
                disabled={loadingMore}
              >
                <i className="bi bi-clock-history" />
                {loadingMore ? "Đang tải..." : "Xem tin nhắn cũ hơn"}
              </button>
            )}

            {isLoadingMessages && messages.length === 0 && (
              <div className="text-center py-5 text-muted">
                <div
                  className="spinner-border spinner-border-sm mb-2"
                  role="status"
                />
                <p style={{ fontSize: "13px" }}>Đang tải lịch sử tin nhắn...</p>
              </div>
            )}

            {messages.length === 0 && !isLoadingMessages && (
              <div className="welcome-message">
                <p>Xin chào! 👋</p>
                <p>Bạn đang tìm trang phục nào ạ? Mình giúp được ngay nè!</p>
              </div>
            )}

            {messages.map((msg, index) => {
              const isAiMessage =
                msg.sender_type === "ai" ||
                msg.sender_role === "ai" ||
                msg.role === "bot";
              const isStaff =
                msg.sender_role === "staff" || msg.sender_role === "admin";
              const isCustomer =
                !isAiMessage &&
                !isStaff &&
                (msg.sender_role === "customer" || msg.role === "user");
              const {
                fileUrl,
                fileName,
                fileSize,
                messageType,
                displayCaption,
                attachmentsList,
              } = resolveMedia(msg);
              const textContent =
                displayCaption || msg.content || msg.text || "";
              const timeString = formatChatTime(msg.created_at);

              const hasReactions =
                Boolean(msg.reaction_summary?.total > 0) ||
                Boolean(
                  Array.isArray(msg.reactions) && msg.reactions.length > 0,
                );

              const myReaction = Array.isArray(msg.reactions)
                ? msg.reactions.find(
                  (r) => String(r.account_id) === String(currentAccountId),
                )
                : null;
              const myReactionEmoji = myReaction?.reaction || null;

              const renderActionButtons = (pickerKey, replyPayload) =>
                msg.message_id ? (
                  <div className="chatbot-msg-actions">
                    {/* Nút thả biểu cảm (Reaction) */}
                    <button
                      type="button"
                      className={`chatbot-msg-action-btn react-btn${activePickerMessageId === pickerKey ? " active" : ""
                        }`}
                      title="Bày tỏ cảm xúc"
                      onClick={(e) => {
                        e.stopPropagation();
                        setActivePickerMessageId((prev) =>
                          prev === pickerKey ? null : pickerKey,
                        );
                      }}
                    >
                      <svg
                        width="14"
                        height="14"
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
                      className="chatbot-msg-action-btn reply-btn"
                      title="Trả lời tin nhắn"
                      onClick={() => setReplyingTo(replyPayload)}
                    >
                      <svg
                        width="13"
                        height="13"
                        viewBox="0 0 24 24"
                        fill="#0084ff"
                      >
                        <path d="M14.017 21v-7.391c0-5.704 3.731-9.57 8.983-10.609l.995 2.151c-2.432.917-3.995 3.638-3.995 5.849h4v10h-9.983zm-14.017 0v-7.391c0-5.704 3.748-9.57 9-10.609l.996 2.151c-2.433.917-3.996 3.638-3.996 5.849h3.983v10h-9.983z" />
                      </svg>
                    </button>
                  </div>
                ) : null;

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
                    _localUrl:
                      msg._localFileUrl ||
                      attachmentsList?.[0]?._localUrl ||
                      null,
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
              const hasProducts =
                !isCustomer &&
                Array.isArray(msg.products) &&
                msg.products.length > 0;
              const productCount = hasProducts ? msg.products.length : 0;
              const hasOutfits = !isCustomer && Array.isArray(msg.outfits) && msg.outfits.length > 0;
              const groups = productGroups(msg);
              const hasExplicitQuickReplies = Array.isArray(msg.quick_replies);
              const effectiveQuickReplies =
                !isCustomer && !isStaff && !msg.isError
                  ? (msg.styling_state ? (msg.quick_replies || []).slice(0, 4) : filterMultiProductQuickReplies(
                    hasExplicitQuickReplies
                      ? msg.quick_replies
                      : buildContextualQuickReplies(textContent, productCount),
                    productCount
                  ))
                  : [];
              const parsedProductMsg = hasProducts && !hasOutfits
                ? parseBotProductMessage(textContent, msg.products)
                : null;
              const displayText = parsedProductMsg
                ? parsedProductMsg.introText
                : textContent;
              const externalCaption = isPureExternalImages
                ? displayCaption
                : displayText;
              const showExternalStaffBadge = isStaff && externalImages.length > 0;
              const showBubbleBody =
                !isPureExternalImages ||
                Boolean(externalCaption) ||
                Boolean(msg.reply_to);

              return (
                <div
                  id={`chatbot-msg-${msg.message_id}`}
                  key={msg.message_id || index}
                  className={`message-row ${isCustomer ? "user" : "bot"}${hasReactions ? " has-reactions" : ""
                    }${hasProducts ? " has-products" : ""}`}
                >
                  {!isCustomer && (
                    <div className="bot-avatar">
                      <img src={BOT_AVATAR} alt="" />
                    </div>
                  )}
                  <div
                    className={`chatbot-msg-main ${isCustomer ? "user" : "bot"}`}
                  >
                    {!hasProducts && renderActionButtons(msg.message_id, msg)}

                    {/* Thanh chọn biểu cảm nổi bên trên tin nhắn */}
                    {!hasProducts &&
                      activePickerMessageId === msg.message_id && (
                        <ReactionPicker
                          currentReaction={myReactionEmoji}
                          onSelectReaction={(emoji) => {
                            setActivePickerMessageId(null);
                            handleReactToMessage(msg.message_id, emoji);
                          }}
                          onRemoveReaction={() => {
                            setActivePickerMessageId(null);
                            handleRemoveReaction(msg.message_id);
                          }}
                          onClose={() => setActivePickerMessageId(null)}
                        />
                      )}

                    {/* Nhãn nhân viên hỗ trợ hiển thị phía trên ảnh khi admin/staff gửi ảnh */}
                    {showExternalStaffBadge && (
                      <span className="sender-badge chatbot-external-sender">
                        <i className="bi bi-person-badge me-1" />
                        Nhân viên hỗ trợ
                      </span>
                    )}

                    {/* Ảnh đính kèm (1 ảnh hoặc nhiều ảnh) hiển thị bên ngoài khung viền bong bóng, nằm phía trên tin nhắn */}
                    {externalImages.length === 1 && (
                      <div className="chatbot-external-media">
                        <a
                          href={externalImages[0].file_url}
                          target="_blank"
                          rel="noopener noreferrer"
                          title="Bấm để xem ảnh đầy đủ"
                        >
                          <img
                            src={
                              externalImages[0]._localUrl ||
                              externalImages[0].file_url
                            }
                            alt={
                              externalImages[0].file_name || "Hình ảnh đính kèm"
                            }
                            className="chatbot-external-img"
                          />
                        </a>
                      </div>
                    )}
                    {externalImages.length > 1 && (
                      <div
                        className={`chatbot-external-media-grid${externalImages.length === 2 ? " count-2" : ""
                          }`}
                      >
                        {externalImages.map((att, idx) => (
                          <div
                            key={att.attachment_id || idx}
                            className="chatbot-external-media-item"
                          >
                            <a
                              href={att.file_url}
                              target="_blank"
                              rel="noopener noreferrer"
                              title={`Xem ảnh: ${att.file_name || "đính kèm"}`}
                            >
                              <img
                                src={att._localUrl || att.file_url}
                                alt={att.file_name || "Hình ảnh đính kèm"}
                                className="chatbot-external-grid-img"
                              />
                            </a>
                          </div>
                        ))}
                      </div>
                    )}

                    {showBubbleBody && (
                      <div
                        className={
                          hasProducts ? "chatbot-item-interactive" : undefined
                        }
                      >
                        {hasProducts &&
                          renderActionButtons(`${msg.message_id}::intro`, {
                            ...msg,
                            content: displayText,
                          })}
                        {hasProducts &&
                          activePickerMessageId ===
                          `${msg.message_id}::intro` && (
                            <ReactionPicker
                              currentReaction={myReactionEmoji}
                              onSelectReaction={(emoji) => {
                                setActivePickerMessageId(null);
                                handleReactToMessage(msg.message_id, emoji);
                              }}
                              onRemoveReaction={() => {
                                setActivePickerMessageId(null);
                                handleRemoveReaction(msg.message_id);
                              }}
                              onClose={() => setActivePickerMessageId(null)}
                            />
                          )}
                        <div
                          className={`bubble ${isCustomer ? "user" : "bot"}${hasReactions ? " has-reactions" : ""}`}
                        >
                          {/* Trích dẫn tin nhắn reply nếu có */}
                          {msg.reply_to &&
                            (() => {
                              const quotedProduct = extractReplyProduct(
                                msg.reply_to,
                                msg,
                              );
                              return (
                                <div
                                  className={`chatbot-reply-quote${quotedProduct ? " is-product" : ""}`}
                                  onClick={() =>
                                    scrollToMessage(msg.reply_to.message_id)
                                  }
                                  title="Bấm để cuộn đến tin nhắn gốc"
                                >
                                  <div className="chatbot-reply-quote-sender">
                                    <svg
                                      width="10"
                                      height="10"
                                      viewBox="0 0 24 24"
                                      fill="currentColor"
                                      className="me-1"
                                    >
                                      <path d="M14.017 21v-7.391c0-5.704 3.731-9.57 8.983-10.609l.995 2.151c-2.432.917-3.995 3.638-3.995 5.849h4v10h-9.983zm-14.017 0v-7.391c0-5.704 3.748-9.57 9-10.609l.996 2.151c-2.433.917-3.996 3.638-3.996 5.849h3.983v10h-9.983z" />
                                    </svg>
                                    <span>
                                      {quotedProduct
                                        ? `${getReplySenderName(msg.reply_to)} · Sản phẩm`
                                        : getReplySenderName(msg.reply_to)}
                                    </span>
                                  </div>
                                  {quotedProduct ? (
                                    <div className="chatbot-reply-product">
                                      <div className="chatbot-reply-product-thumb">
                                        <ProductImage
                                          src={quotedProduct.image_url}
                                          alt={quotedProduct.product_name}
                                        />
                                      </div>
                                      <div className="chatbot-reply-product-info">
                                        <div className="chatbot-reply-product-name">
                                          {quotedProduct.product_name}
                                        </div>
                                        {quotedProduct.currentPrice > 0 && (
                                          <div className="chatbot-reply-product-price-row">
                                            <span className="chatbot-reply-product-price">
                                              {quotedProduct.currentPrice.toLocaleString("vi-VN")}{" "}
                                              đ
                                            </span>
                                            {quotedProduct.hasDiscount && (
                                              <span className="chatbot-reply-product-original">
                                                {quotedProduct.original_price.toLocaleString("vi-VN")}{" "}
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
                                          className="chatbot-reply-product-link"
                                          title="Xem chi tiết sản phẩm"
                                          onClick={(e) => e.stopPropagation()}
                                        >
                                          <i className="bi bi-box-arrow-up-right" />
                                        </Link>
                                      )}
                                    </div>
                                  ) : (
                                    <div className="chatbot-reply-quote-text">
                                      {getReplyPreview(msg.reply_to)}
                                    </div>
                                  )}
                                </div>
                              );
                            })()}

                          {isStaff && !showExternalStaffBadge && (
                            <span className="sender-badge">
                              <i className="bi bi-person-badge me-1" />
                              Nhân viên hỗ trợ
                            </span>
                          )}

                          {/* Hiển thị các tệp tin không phải ảnh khi tin nhắn có từ 2 tệp đính kèm trở lên (ảnh đã tách lên trên bong bóng) */}
                          {attachmentsList &&
                            attachmentsList.length > 1 &&
                            nonImageAttachments.length > 0 ? (
                            <div className="chatbot-multi-attachments">
                              <div
                                style={{
                                  display: "flex",
                                  flexWrap: "wrap",
                                  gap: "6px",
                                  maxWidth: "320px",
                                  marginTop: "2px",
                                  marginBottom: "4px",
                                }}
                              >
                                {nonImageAttachments.map((att, idx) => {
                                  const attUrl = att.file_url;
                                  const attName = att.file_name || "file";
                                  const attType = (
                                    att.file_type || ""
                                  ).toLowerCase();
                                  const ext = (
                                    attName.split(".").pop() || ""
                                  ).toLowerCase();
                                  const isVid =
                                    attType.startsWith("video/") ||
                                    [
                                      "mp4",
                                      "mov",
                                      "webm",
                                      "mkv",
                                      "avi",
                                    ].includes(ext);
                                  const isAud =
                                    attType.startsWith("audio/") ||
                                    ["mp3", "wav", "ogg", "m4a"].includes(ext);

                                  if (isVid) {
                                    return (
                                      <div
                                        key={att.attachment_id || idx}
                                        style={{
                                          width: "100%",
                                          maxWidth: "280px",
                                          marginBottom: "4px",
                                        }}
                                      >
                                        <video
                                          controls
                                          src={attUrl}
                                          style={{
                                            width: "100%",
                                            borderRadius: "8px",
                                            maxHeight: "180px",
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
                                          maxWidth: "260px",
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
                                      className="chatbot-file-box"
                                      style={{
                                        width: "100%",
                                        marginBottom: "4px",
                                      }}
                                    >
                                      <a
                                        href={attUrl}
                                        target="_blank"
                                        rel="noopener noreferrer"
                                        download={attName || true}
                                        className="chatbot-file-link"
                                        title="Bấm để tải về"
                                      >
                                        <div className="chatbot-file-icon">
                                          <i className="bi bi-file-earmark-arrow-down-fill" />
                                        </div>
                                        <div className="chatbot-file-meta">
                                          <div
                                            className="chatbot-file-title"
                                            title={attName}
                                          >
                                            {attName}
                                          </div>
                                          {att.file_size && (
                                            <div className="chatbot-file-size">
                                              {formatFileSize(att.file_size)}
                                            </div>
                                          )}
                                        </div>
                                        <i className="bi bi-download chatbot-file-dl-icon" />
                                      </a>
                                    </div>
                                  );
                                })}
                              </div>
                              {displayCaption && (
                                <div className="chatbot-media-caption">
                                  {displayCaption}
                                </div>
                              )}
                            </div>
                          ) : (
                            <>
                              {/* 1. Ảnh đơn hoặc nhiều ảnh đã tách ra ngoài bong bóng ở phía trên; nếu có caption thì hiện chữ trong bong bóng */}
                              {isPureExternalImages && externalCaption && (
                                <div className="bubble-content">
                                  {renderFormattedText(externalCaption)}
                                </div>
                              )}

                              {/* 2. Tin nhắn video */}
                              {fileUrl && messageType === "video" && (
                                <div className="chatbot-media-box">
                                  <video
                                    controls
                                    src={fileUrl}
                                    className="chatbot-video-preview"
                                    preload="metadata"
                                  >
                                    Trình duyệt không hỗ trợ phát video này.
                                  </video>
                                  {textContent && (
                                    <div className="chatbot-media-caption">
                                      {textContent}
                                    </div>
                                  )}
                                </div>
                              )}

                              {/* 3. Tin nhắn âm thanh */}
                              {fileUrl && messageType === "audio" && (
                                <div className="chatbot-media-box">
                                  <audio
                                    controls
                                    src={fileUrl}
                                    className="chatbot-audio-preview"
                                  />
                                  {textContent && (
                                    <div className="chatbot-media-caption">
                                      {textContent}
                                    </div>
                                  )}
                                </div>
                              )}

                              {/* 4. Tin nhắn tệp tin / tài liệu */}
                              {fileUrl && messageType === "file" && (
                                <div className="chatbot-file-box">
                                  <a
                                    href={fileUrl}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    download={fileName || true}
                                    className="chatbot-file-link"
                                    title="Bấm để tải về"
                                  >
                                    <div className="chatbot-file-icon">
                                      <i className="bi bi-file-earmark-arrow-down-fill" />
                                    </div>
                                    <div className="chatbot-file-meta">
                                      <div
                                        className="chatbot-file-title"
                                        title={fileName || "Tệp tin"}
                                      >
                                        {fileName || "Tệp tin đính kèm"}
                                      </div>
                                      {fileSize && (
                                        <div className="chatbot-file-size">
                                          {formatFileSize(fileSize)}
                                        </div>
                                      )}
                                    </div>
                                    <i className="bi bi-download chatbot-file-dl-icon" />
                                  </a>
                                  {textContent && (
                                    <div className="chatbot-media-caption">
                                      {textContent}
                                    </div>
                                  )}
                                </div>
                              )}
                            </>
                          )}

                          {/* 5. Tin nhắn văn bản thuần túy */}
                          {!fileUrl &&
                            (!attachmentsList ||
                              attachmentsList.length === 0) && (
                              <div className="bubble-content">
                                {renderFormattedText(displayText)}
                              </div>
                            )}

                          {msg.requiresLogin && !loggedIn && (
                            <div
                              style={{
                                marginTop: "10px",
                                fontSize: "13px",
                                textAlign: "center",
                                fontStyle: "italic",
                                color: "#7a7a7a",
                              }}
                            >
                              <Link
                                to="/tai-khoan/dang-nhap"
                                style={{
                                  color: "#9b2c3b",
                                  fontWeight: 600,
                                  textDecoration: "underline",
                                  textUnderlineOffset: "3px",
                                }}
                              >
                                Đăng nhập
                              </Link>{" "}
                              để kết nối với nhân viên CSKH
                            </div>
                          )}

                          {timeString && !hasProducts && (
                            <div className="bubble-time">{timeString}</div>
                          )}
                          {!hasProducts &&
                            !isCustomer &&
                            index === messages.length - 1 &&
                            !isWaitingForAi &&
                            effectiveQuickReplies.length > 0 && (
                              <div
                                style={{
                                  display: "flex",
                                  flexWrap: "wrap",
                                  gap: "6px",
                                  marginTop: "8px",
                                }}
                              >
                                {effectiveQuickReplies.map((chip) => (
                                  <button
                                    key={chip}
                                    type="button"
                                    onClick={() => send(chip)}
                                    style={{
                                      border: "1px solid #9b2c3b",
                                      backgroundColor: "#fff",
                                      color: "#9b2c3b",
                                      borderRadius: "999px",
                                      padding: "5px 12px",
                                      fontSize: "12px",
                                      fontWeight: 500,
                                      cursor: "pointer",
                                      transition: "all 0.15s ease",
                                    }}
                                    onMouseEnter={(e) => {
                                      e.currentTarget.style.backgroundColor =
                                        "#9b2c3b";
                                      e.currentTarget.style.color = "#fff";
                                    }}
                                    onMouseLeave={(e) => {
                                      e.currentTarget.style.backgroundColor =
                                        "#fff";
                                      e.currentTarget.style.color = "#9b2c3b";
                                    }}
                                  >
                                    {chip}
                                  </button>
                                ))}
                              </div>
                            )}
                          {/* Huy hiệu tổng hợp cảm xúc gắn ở chân tin nhắn (như ảnh mẫu) */}
                          {hasReactions && (
                            <ReactionBadge
                              messageId={msg.message_id}
                              reactions={msg.reactions}
                              summary={msg.reaction_summary}
                              currentAccountId={currentAccountId}
                              own={isCustomer}
                              onClick={() =>
                                setDetailModalMessageId(msg.message_id)
                              }
                            />
                          )}
                        </div>
                      </div>
                    )}

                    {/* Danh sách thẻ sản phẩm tách riêng bên ngoài bong bóng chữ */}
                    {hasProducts && (
                      <div className="chatbot-products">
                        {groups.map((group, groupIndex) => <Fragment key={group.outfit?.outfit_id || 'products'}>
                          {group.outfit && <div className="bubble bot" style={{ marginBottom: 8, marginTop: groupIndex ? 12 : 0 }}>
                            <strong>Bộ {groupIndex + 1}: {group.outfit.title}</strong>
                            <p>{group.outfit.reason}</p>
                            {group.outfit.anchor?.source === 'customer' && <p>Giá bên dưới chỉ tính món của shop.</p>}
                            <strong>Tổng: {Number(group.outfit.total_price).toLocaleString('vi-VN')} đ</strong>
                            {(group.outfit.warnings || []).map(w => <p key={w}>{w}</p>)}
                          </div>}
                          {group.products.map((product, pIdx) => {
                            const productKey = String(product.product_id || product.id || pIdx);
                            const cardPickerKey = `${msg.message_id}::product::${group.outfit?.outfit_id || ''}${productKey}`;
                            const cardEmoji = cardReactions[cardPickerKey] || null;
                            const parsedDesc =
                              !group.outfit
                                ? parsedProductMsg?.descriptionsByProductId?.[
                                productKey
                                ] || ""
                                : "";
                            const rawDesc =
                              (parsedDesc ? product.description : "") ||
                              (!parsedDesc
                                ? parsedProductMsg?.descriptionsByProductId?.[
                                productKey
                                ] || product.description
                                : "") ||
                              "";
                            const aiDesc = summarizeProductDescription(rawDesc);
                            const currentPrice = Number(
                              product.discount_price ??
                              product.original_price ??
                              0,
                            );
                            const originalPrice = Number(
                              product.original_price ?? 0,
                            );
                            const hasDiscount =
                              originalPrice > currentPrice && currentPrice > 0;
                            const cardReplyPayload = {
                              ...msg,
                              content: `${product.product_name} (${currentPrice.toLocaleString("vi-VN")} đ)`,
                              _replyProduct: product,
                              reply_product: product,
                            };

                            return (
                              <Fragment key={productKey || product.product_name}>
                                {!group.outfit && parsedDesc && (
                                  <div
                                    className="bubble bot"
                                    style={{ marginBottom: 8, marginTop: pIdx ? 12 : 0 }}
                                  >
                                    <strong>{pIdx + 1}. {product.product_name}</strong>
                                    <p style={{ margin: "4px 0 0" }}>
                                      {renderFormattedText(parsedDesc)}
                                    </p>
                                  </div>
                                )}
                                <div
                                  className={`chatbot-item-interactive${cardEmoji ? " has-card-reaction" : ""
                                    }`}
                                >
                                  {renderActionButtons(
                                    cardPickerKey,
                                    cardReplyPayload,
                                  )}
                                  {activePickerMessageId === cardPickerKey && (
                                    <ReactionPicker
                                      currentReaction={cardEmoji}
                                      onSelectReaction={(emoji) => {
                                        setActivePickerMessageId(null);
                                        handleReactToProductCard(
                                          cardPickerKey,
                                          emoji,
                                        );
                                      }}
                                      onRemoveReaction={() => {
                                        setActivePickerMessageId(null);
                                        handleRemoveProductCardReaction(
                                          cardPickerKey,
                                        );
                                      }}
                                      onClose={() => setActivePickerMessageId(null)}
                                    />
                                  )}
                                  <Link
                                    className="chatbot-product"
                                    to={`/san-pham/${encodeURIComponent(product.product_id || product.id)}`}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                  >
                                    <div className="chatbot-product-thumb">
                                      <ProductImage
                                        src={
                                          product.image_url ||
                                          product.image_urls ||
                                          product.payload?.image_url ||
                                          product.payload?.image_urls
                                        }
                                        alt={product.product_name || ""}
                                      />
                                    </div>
                                    <div className="chatbot-product-info">
                                      <div className="chatbot-product-name">
                                        {product.product_name}
                                      </div>
                                      <div className="chatbot-product-price-row">
                                        <span className="chatbot-product-price">
                                          {currentPrice.toLocaleString("vi-VN")} đ
                                        </span>
                                        {hasDiscount && (
                                          <span className="chatbot-product-original">
                                            {originalPrice.toLocaleString("vi-VN")}{" "}
                                            đ
                                          </span>
                                        )}
                                      </div>
                                      {aiDesc && (
                                        <div className="chatbot-product-desc">
                                          {aiDesc}
                                        </div>
                                      )}
                                    </div>
                                  </Link>
                                  {cardEmoji && (
                                    <button
                                      type="button"
                                      className="support-reaction-badge chatbot-card-reaction-badge"
                                      title="Bấm để gỡ cảm xúc"
                                      onClick={() =>
                                        handleRemoveProductCardReaction(
                                          cardPickerKey,
                                        )
                                      }
                                    >
                                      <span>{cardEmoji}</span>
                                      <span className="reaction-count">1</span>
                                    </button>
                                  )}
                                </div>
                              </Fragment>
                            );
                          })}
                        </Fragment>)}
                      </div>
                    )}

                    {/* Câu kết & quick replies sau danh sách sản phẩm */}
                    {hasProducts && parsedProductMsg?.outroText && (
                      <div className="chatbot-item-interactive chatbot-outro-wrap">
                        {renderActionButtons(`${msg.message_id}::outro`, {
                          ...msg,
                          content: parsedProductMsg.outroText,
                        })}
                        {activePickerMessageId ===
                          `${msg.message_id}::outro` && (
                            <ReactionPicker
                              currentReaction={myReactionEmoji}
                              onSelectReaction={(emoji) => {
                                setActivePickerMessageId(null);
                                handleReactToMessage(msg.message_id, emoji);
                              }}
                              onRemoveReaction={() => {
                                setActivePickerMessageId(null);
                                handleRemoveReaction(msg.message_id);
                              }}
                              onClose={() => setActivePickerMessageId(null)}
                            />
                          )}
                        <div className="bubble bot chatbot-outro-bubble">
                          <div className="bubble-content">
                            {renderFormattedText(parsedProductMsg.outroText)}
                          </div>
                          {timeString && (
                            <div className="bubble-time">{timeString}</div>
                          )}
                        </div>
                      </div>
                    )}

                    {hasProducts &&
                      !parsedProductMsg?.outroText &&
                      timeString && (
                        <div className="chatbot-external-footer bot">
                          <span className="chatbot-external-time">
                            {timeString}
                          </span>
                        </div>
                      )}

                    {hasProducts &&
                      index === messages.length - 1 &&
                      !isWaitingForAi &&
                      effectiveQuickReplies.length > 0 && (
                        <div
                          style={{
                            display: "flex",
                            flexWrap: "wrap",
                            gap: "6px",
                            marginTop: "8px",
                          }}
                        >
                          {effectiveQuickReplies.map((chip) => (
                            <button
                              key={chip}
                              type="button"
                              onClick={() => send(chip)}
                              style={{
                                border: "1px solid #9b2c3b",
                                backgroundColor: "#fff",
                                color: "#9b2c3b",
                                borderRadius: "999px",
                                padding: "5px 12px",
                                fontSize: "12px",
                                fontWeight: 500,
                                cursor: "pointer",
                                transition: "all 0.15s ease",
                              }}
                              onMouseEnter={(e) => {
                                e.currentTarget.style.backgroundColor =
                                  "#9b2c3b";
                                e.currentTarget.style.color = "#fff";
                              }}
                              onMouseLeave={(e) => {
                                e.currentTarget.style.backgroundColor = "#fff";
                                e.currentTarget.style.color = "#9b2c3b";
                              }}
                            >
                              {chip}
                            </button>
                          ))}
                        </div>
                      )}

                    {!showBubbleBody && (
                      <div
                        className={`chatbot-external-footer ${isCustomer ? "user" : "bot"}`}
                      >
                        {timeString && (
                          <span className="chatbot-external-time">
                            {timeString}
                          </span>
                        )}
                        {hasReactions && (
                          <ReactionBadge
                            messageId={msg.message_id}
                            reactions={msg.reactions}
                            summary={msg.reaction_summary}
                            currentAccountId={currentAccountId}
                            own={isCustomer}
                            onClick={() =>
                              setDetailModalMessageId(msg.message_id)
                            }
                          />
                        )}
                      </div>
                    )}
                  </div>
                </div>
              );
            })}

            {/* Modal chi tiết danh sách người thả cảm xúc */}
            {detailModalMessageId && (
              <ReactionDetailModal
                messageId={detailModalMessageId}
                isOpen={Boolean(detailModalMessageId)}
                onClose={() => setDetailModalMessageId(null)}
                currentAccountId={currentAccountId}
                onRemoveMyReaction={(mId) => handleRemoveReaction(mId)}
              />
            )}

            {isWaitingForAi && (
              <div className="message-row bot">
                <div className="bot-avatar">
                  <img src={BOT_AVATAR} alt="" />
                </div>
                <div
                  className="bubble bot typing"
                  role="status"
                  aria-label="Đang trả lời"
                >
                  <span className="dot"></span>
                  <span className="dot"></span>
                  <span className="dot"></span>
                </div>
              </div>
            )}
            <div ref={messagesEndRef} />
          </div>

          {/* Nút nổi cuộn xuống đáy khi người dùng đã kéo lên */}
          {showScrollBottom && (
            <button
              type="button"
              className="chatbot-scroll-bottom-btn"
              onClick={() => scrollToBottom("smooth")}
              title="Cuộn xuống tin mới nhất"
              aria-label="Cuộn xuống tin mới nhất"
            >
              <i className="bi bi-chevron-down" />
            </button>
          )}

          {/* Thanh xem trước danh sách tệp tin trước khi gửi */}
          {filePreviews.length > 0 && (
            <div
              className="chatbot-file-preview-bar"
              style={{
                display: "flex",
                flexWrap: "wrap",
                gap: "8px",
                maxHeight: "130px",
                overflowY: "auto",
                padding: "8px 12px",
                background: "#f8f9fa",
                borderTop: "1px solid #e9ecef",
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
                      alt="Preview"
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
                      onClick={() => removeSelectedFileAt(idx)}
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
                      maxWidth: "200px",
                    }}
                  >
                    <i
                      className="bi bi-file-earmark text-primary"
                      style={{ fontSize: "16px" }}
                    />
                    <span
                      style={{
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                        whiteSpace: "nowrap",
                        maxWidth: "110px",
                      }}
                      title={p.name}
                    >
                      {p.name}
                    </span>
                    <button
                      type="button"
                      onClick={() => removeSelectedFileAt(idx)}
                      style={{
                        background: "none",
                        border: "none",
                        color: "#dc3545",
                        cursor: "pointer",
                        padding: 0,
                        lineHeight: 1,
                      }}
                      title="Xóa tệp này"
                    >
                      <i className="bi bi-x-circle-fill" />
                    </button>
                  </div>
                ),
              )}
            </div>
          )}

          {/* Thanh hiển thị tin nhắn đang được Reply */}
          {replyingTo &&
            (() => {
              const bannerProduct = extractReplyProduct(replyingTo);
              return (
                <div
                  className={`chatbot-reply-banner${bannerProduct ? " is-product" : ""}`}
                >
                  {bannerProduct ? (
                    <div className="chatbot-reply-banner-product">
                      <div className="chatbot-reply-banner-thumb">
                        <ProductImage
                          src={bannerProduct.image_url}
                          alt={bannerProduct.product_name}
                        />
                      </div>
                      <div className="chatbot-reply-banner-body">
                        <div className="chatbot-reply-banner-title">
                          <svg
                            width="12"
                            height="12"
                            viewBox="0 0 24 24"
                            fill="#0084ff"
                            className="me-1"
                            style={{
                              display: "inline-block",
                              verticalAlign: "-2px",
                            }}
                          >
                            <path d="M14.017 21v-7.391c0-5.704 3.731-9.57 8.983-10.609l.995 2.151c-2.432.917-3.995 3.638-3.995 5.849h4v10h-9.983zm-14.017 0v-7.391c0-5.704 3.748-9.57 9-10.609l.996 2.151c-2.433.917-3.996 3.638-3.996 5.849h3.983v10h-9.983z" />
                          </svg>
                          <span>Trả lời sản phẩm</span>
                        </div>
                        <div
                          className="chatbot-reply-banner-product-name"
                          title={bannerProduct.product_name}
                        >
                          {bannerProduct.product_name}
                        </div>
                        {bannerProduct.currentPrice > 0 && (
                          <div className="chatbot-reply-banner-product-price">
                            <span>
                              {bannerProduct.currentPrice.toLocaleString("vi-VN")}{" "}
                              đ
                            </span>
                            {bannerProduct.hasDiscount && (
                              <span className="chatbot-reply-banner-product-original">
                                {bannerProduct.original_price.toLocaleString("vi-VN")}{" "}
                                đ
                              </span>
                            )}
                          </div>
                        )}
                      </div>
                    </div>
                  ) : (
                    <div className="chatbot-reply-banner-body">
                      <div className="chatbot-reply-banner-title">
                        <svg
                          width="12"
                          height="12"
                          viewBox="0 0 24 24"
                          fill="#0084ff"
                          className="me-1"
                          style={{
                            display: "inline-block",
                            verticalAlign: "-2px",
                          }}
                        >
                          <path d="M14.017 21v-7.391c0-5.704 3.731-9.57 8.983-10.609l.995 2.151c-2.432.917-3.995 3.638-3.995 5.849h4v10h-9.983zm-14.017 0v-7.391c0-5.704 3.748-9.57 9-10.609l.996 2.151c-2.433.917-3.996 3.638-3.996 5.849h3.983v10h-9.983z" />
                        </svg>
                        <span>Trả lời</span>
                      </div>
                      <div
                        className="chatbot-reply-banner-text"
                        title={getReplyPreview(replyingTo)}
                      >
                        {getReplyPreview(replyingTo)}
                      </div>
                    </div>
                  )}
                  <button
                    type="button"
                    className="chatbot-reply-banner-close"
                    onClick={() => setReplyingTo(null)}
                    title="Hủy trả lời (Esc)"
                  >
                    <i className="bi bi-x-lg" />
                  </button>
                </div>
              );
            })()}

          <div className="chatbot-input-area">
            <input
              type="file"
              ref={fileInputRef}
              style={{ display: "none" }}
              onChange={handleFileChange}
              accept="image/*,video/*,.pdf,.doc,.docx,.xls,.xlsx,.txt,.zip,.rar"
              multiple
            />
            <button
              type="button"
              className="attach-btn"
              onClick={() => fileInputRef.current?.click()}
              title="Đính kèm hình ảnh, video hoặc tệp tin (chọn nhiều tệp)"
              aria-label="Đính kèm tệp"
            >
              <i className="bi bi-paperclip" />
            </button>

            <input
              ref={inputRef}
              value={message}
              onChange={(e) => setMessage(e.target.value)}
              onPaste={handlePaste}
              placeholder={
                filePreviews.length > 0
                  ? `Thêm chú thích cho ${filePreviews.length} tệp tin (tùy chọn)...`
                  : replyingTo
                    ? "Trả lời tin nhắn..."
                    : messages.length > 0 &&
                        (conversationStatus === "processing" ||
                          conversationStatus === "active" ||
                          handedOffToStaff)
                      ? "Nhắn tin cho nhân viên hỗ trợ..."
                      : "Hỏi về trang phục, so sánh, giá tốt..."
              }
              aria-label="Tin nhắn cho trợ lý Selene"
              maxLength={2000}
              onKeyDown={(e) => {
                if (e.key === "Escape" && replyingTo) {
                  setReplyingTo(null);
                } else if (
                  e.key === "Enter" &&
                  !e.shiftKey &&
                  !e.nativeEvent.isComposing
                ) {
                  e.preventDefault();
                  send();
                }
              }}
            />
            <button
              type="button"
              className={`send-btn ${!message.trim() && filePreviews.length === 0 ? "disabled" : ""}`}
              onClick={() => send()}
              disabled={!message.trim() && filePreviews.length === 0}
              aria-label="Gửi tin nhắn"
            >
              <svg viewBox="0 0 24 24" fill="currentColor">
                <path d="M2.01 21L23 12 2.01 3 2 10l15 2-15 2z" />
              </svg>
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

export default Chatbot;
