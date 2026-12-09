import test from 'node:test';
import assert from 'node:assert/strict';

// Isolated test process. No real credentials, HTTP calls or database writes.
process.env.SUPABASE_URL = 'https://example.supabase.co';
process.env.SUPABASE_KEY = 'fixture-key-not-a-secret';
process.env.JWT_ACCESS_SECRET = 'fixture-only-not-used-for-authentication';
const { supabase } = await import('../src/configs/supabase.js');
const { MessageModel } = await import('../src/models/message.model.js');
const { AttachmentModel } = await import('../src/models/attachment.model.js');
const { ReactionModel } = await import('../src/models/reaction.model.js');
AttachmentModel.findByMessageIds = async () => [];
ReactionModel.findByMessageIds = async () => [];
ReactionModel.findByMessageId = async () => [];
const rows = [];
supabase.from = () => {
  let inserted = null;
  let id = null;
  const query = {
    insert(values) { inserted = values[0]; rows.push(inserted); return query; },
    select() { return query; },
    eq(field, value) { if (field === 'message_id') id = value; return query; },
    order() { return query; }, limit() { return query; },
    single: async () => ({ data: inserted }),
    maybeSingle: async () => ({ data: rows.find(row => row.message_id === id) }),
    then(resolve, reject) { return Promise.resolve({ data: rows }).then(resolve, reject); },
  };
  return query;
};

test('model persists metadata, decodes reload and binds state to the real conversation', async () => {
  const metadata = { products: [{ product_id: 'fixture-product', product_name: 'Fixture' }],
    outfits: [{ outfit_id: 'o1', items: [{ product_id: 'fixture-product' }], total_price: 1 }],
    styling_state: { session_id: 'guest-before-login' } };
  const created = await MessageModel.create({ messageId: 'm1', conversationId: 'real-conversation',
    content: 'Visible reply', senderType: 'ai', stylingMetadata: metadata });
  assert.match(rows[0].content, /selene_styling_v1/);
  assert.equal(created.content, 'Visible reply');
  const reloaded = await MessageModel.findById('m1');
  assert.equal(reloaded.content, 'Visible reply');
  assert.equal(reloaded.styling_state.session_id, 'real-conversation');
  assert.equal(reloaded.outfits[0].items[0].product_id, 'fixture-product');
  const history = await MessageModel.findByConversation('real-conversation');
  assert.equal(history.messages[0].outfits.length, 1);
  assert.equal(history.messages[0].content, 'Visible reply');
});

test('ordinary user and support messages retain plain text storage', async () => {
  const created = await MessageModel.create({ messageId: 'm2', conversationId: 'real-conversation',
    content: 'Ordinary support text', senderType: 'user' });
  assert.equal(rows[1].content, 'Ordinary support text');
  assert.equal(created.content, 'Ordinary support text');
  assert.equal((await MessageModel.findById('m2')).outfits, undefined);
});

test('reply_product metadata persists on user replies and attaches to reply_to on reload', async () => {
  const taggedProduct = {
    product_id: 'prod-123',
    product_name: 'Quần Short Jean Nữ Cạp Cao',
    image_url: 'https://cdn.example.com/short-jean.jpg',
    original_price: 450000,
    discount_price: 390000,
  };
  const created = await MessageModel.create({
    messageId: 'm3',
    conversationId: 'real-conversation',
    content: 'mẫu này đi',
    senderType: 'user',
    replyToMessageId: 'm1',
    replyProduct: taggedProduct,
  });
  assert.match(rows[2].content, /selene_reply_product_v1/);
  assert.equal(created.content, 'mẫu này đi');
  assert.equal(created.reply_product.product_id, 'prod-123');
  assert.equal(created.reply_product.product_name, 'Quần Short Jean Nữ Cạp Cao');

  const reloaded = await MessageModel.findById('m3');
  assert.equal(reloaded.content, 'mẫu này đi');
  assert.equal(reloaded.reply_product.discount_price, 390000);

  const history = await MessageModel.findByConversation('real-conversation');
  const replyRow = history.messages.find((m) => m.message_id === 'm3');
  assert.equal(replyRow.content, 'mẫu này đi');
  assert.equal(replyRow.reply_to.message_id, 'm1');
  assert.equal(replyRow.reply_to.reply_product.product_id, 'prod-123');
  assert.equal(replyRow.reply_to.reply_product.image_url, 'https://cdn.example.com/short-jean.jpg');
});
