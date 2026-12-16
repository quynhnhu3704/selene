export function productGroups(message) {
  const products = Array.isArray(message.products) ? message.products : [];
  if (!Array.isArray(message.outfits) || !message.outfits.length) return [{ products }];
  const byId = new Map(products.map(p => [String(p.product_id || p.id), p]));
  return message.outfits.map(outfit => ({
    outfit,
    products: [...new Set((outfit.items || []).map(i => String(i.product_id)))].map(id => byId.get(id)).filter(Boolean),
  })).filter(group => group.products.length);
}

export function latestStylingState(messages, sessionId) {
  const lastBot = [...messages].reverse().find(m => m.sender_type === 'ai' || m.sender_role === 'ai' || m.role === 'bot');
  return lastBot?.styling_state?.session_id === sessionId ? lastBot.styling_state : null;
}

export function stylingMetadata(message) {
  if (!message.styling_state && !message.outfits?.length && !message.products?.length) return undefined;
  return { outfits: message.outfits || [], products: message.products || [],
    styling_state: message.styling_state || null, quick_replies: message.quick_replies || [] };
}
