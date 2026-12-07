// Versioned AI-only content envelope avoids a schema migration. All readers decode
// at the model boundary; conversation previews continue to contain plain text.
export function stylingMetadata(value) {
  if (!value || typeof value !== 'object' || !Array.isArray(value.outfits) || value.outfits.length > 3) return null;
  if (Array.isArray(value.products) && value.products.some(p => !p || typeof p !== 'object')) return null;
  const products = Array.isArray(value.products) ? value.products.slice(0, 9).map((p) => ({
    id: String(p.product_id || p.id || ''), product_id: String(p.product_id || p.id || ''),
    product_name: String(p.product_name || '').slice(0, 200),
    image_url: /^https?:\/\//i.test(p.image_url || '') ? p.image_url : null,
    original_price: p.original_price, discount_price: p.discount_price,
  })) : [];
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

export function encodeStyling(content, metadata, senderType) {
  const safe = senderType === 'ai' ? stylingMetadata(metadata) : null;
  return safe ? JSON.stringify({ selene_styling_v1: true, text: content, metadata: safe }) : content;
}

export function decodeStyling(content, senderType) {
  if (senderType !== 'ai' || typeof content !== 'string' || !content.startsWith('{')) return { content };
  try {
    const parsed = JSON.parse(content);
    if (parsed.selene_styling_v1 === true && typeof parsed.text === 'string') {
      return { content: parsed.text, ...(stylingMetadata(parsed.metadata) || {}) };
    }
  } catch { /* Legacy plain text remains unchanged. */ }
  return { content };
}
