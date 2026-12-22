// Versioned AI-only content envelope avoids a schema migration. All readers decode
// at the model boundary; conversation previews continue to contain plain text.
export function stylingMetadata(value) {
  if (!value || typeof value !== 'object' || !Array.isArray(value.outfits) || value.outfits.length > 3) return null;
  if (Array.isArray(value.products) && value.products.some(p => !p || typeof p !== 'object')) return null;
  const products = Array.isArray(value.products) ? value.products.slice(0, 9).map((p) => {
    const rawImg = typeof p.image_url === 'string'
      ? p.image_url.trim()
      : Array.isArray(p.image_urls) && typeof p.image_urls[0] === 'string'
        ? p.image_urls[0].trim()
        : typeof p.payload?.image_url === 'string'
          ? p.payload.image_url.trim()
          : '';
    const imageUrl = rawImg && !/data:image|;base64,/i.test(rawImg) && /^(https?:\/\/|\/)/i.test(rawImg)
      ? rawImg.slice(0, 1000)
      : null;
    const desc = typeof p.description === 'string' ? p.description.trim().slice(0, 300) : undefined;
    return {
      id: String(p.product_id || p.id || ''), product_id: String(p.product_id || p.id || ''),
      product_name: String(p.product_name || '').slice(0, 200),
      image_url: imageUrl,
      original_price: p.original_price, discount_price: p.discount_price,
      ...(desc ? { description: desc } : {}),
    };
  }) : [];
  const ids = new Set(products.map(p => p.product_id));
  if (value.outfits.some(o => !o || !Array.isArray(o.items) || o.items.length > 3 ||
    !Number.isFinite(o.total_price) || o.total_price < 0 ||
    o.items.some(i => !i || !ids.has(String(i.product_id))))) return null;
  const strings = xs => Array.isArray(xs) ? xs.filter(x => typeof x === 'string').slice(0, 30).map(x => x.slice(0, 300)) : [];
  const outfits = value.outfits.map(o => ({
    outfit_id: String(o.outfit_id || '').slice(0, 100), title: String(o.title || '').slice(0, 200),
    reason: String(o.reason || '').slice(0, 1000), total_price: o.total_price,
    occasion: String(o.occasion || '').slice(0, 80), style: String(o.style || '').slice(0, 100),
    anchor: o.anchor && typeof o.anchor === 'object' ? o.anchor : null,
    items: o.items, warnings: strings(o.warnings), rule_ids: strings(o.rule_ids), trend_ids: strings(o.trend_ids),
    score: Number.isFinite(o.score) ? o.score : 0,
  }));
  const result = { outfits, products,
    styling_state: value.styling_state || null,
    quick_replies: Array.isArray(value.quick_replies) ? value.quick_replies.filter(x => typeof x === 'string').slice(0, 4) : [] };
  const encoded = JSON.stringify(result);
  if (encoded.length > 45000 || /data:image|;base64,/i.test(encoded)) return null;
  return result;
}

export function sanitizeReplyProduct(value) {
  if (!value || typeof value !== 'object') return null;
  const productId = String(value.product_id || value.id || '').trim().slice(0, 100);
  const productName = String(value.product_name || value.name || '').trim().slice(0, 200);
  if (!productId && !productName) return null;
  const rawImage = typeof value.image_url === 'string'
    ? value.image_url
    : Array.isArray(value.image_urls) && typeof value.image_urls[0] === 'string'
      ? value.image_urls[0]
      : typeof value.payload?.image_url === 'string'
        ? value.payload.image_url
        : null;
  const trimmedImage = rawImage ? rawImage.trim() : '';
  const imageUrl = trimmedImage && !/data:image|;base64,/i.test(trimmedImage) && /^(https?:\/\/|\/)/i.test(trimmedImage)
    ? trimmedImage.slice(0, 1000)
    : null;
  const toPrice = (v) => {
    if (v === null || v === undefined || v === '') return null;
    const n = Number(v);
    return Number.isFinite(n) && n >= 0 ? n : null;
  };
  const result = {
    id: productId,
    product_id: productId,
    product_name: productName,
    image_url: imageUrl,
    original_price: toPrice(value.original_price),
    discount_price: toPrice(value.discount_price),
  };
  if (JSON.stringify(result).length > 2000) return null;
  return result;
}

export function encodeStyling(content, metadata, senderType, replyProduct = null) {
  const safe = senderType === 'ai' ? stylingMetadata(metadata) : null;
  if (safe) return JSON.stringify({ selene_styling_v1: true, text: content, metadata: safe });
  const safeReplyProduct = sanitizeReplyProduct(replyProduct);
  if (safeReplyProduct) {
    return JSON.stringify({ selene_reply_product_v1: true, text: content, reply_product: safeReplyProduct });
  }
  return content;
}

export function decodeStyling(content, senderType) {
  if (typeof content !== 'string' || !content.startsWith('{')) return { content };
  try {
    const parsed = JSON.parse(content);
    if (senderType === 'ai' && parsed.selene_styling_v1 === true && typeof parsed.text === 'string') {
      return { content: parsed.text, ...(stylingMetadata(parsed.metadata) || {}) };
    }
    if (parsed.selene_reply_product_v1 === true && typeof parsed.text === 'string') {
      const safeReplyProduct = sanitizeReplyProduct(parsed.reply_product);
      return safeReplyProduct
        ? { content: parsed.text, reply_product: safeReplyProduct }
        : { content: parsed.text };
    }
  } catch { /* Legacy plain text remains unchanged. */ }
  return { content };
}
