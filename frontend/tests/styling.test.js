import test from 'node:test';
import assert from 'node:assert/strict';
import { productGroups, latestStylingState, stylingMetadata } from '../src/components/Chatbot/styling.js';
import { encodeStyling, decodeStyling } from '../../backend/chat-service/src/utils/stylingMetadata.js';

const products = [{ product_id: 'a', product_name: 'Áo fixture', original_price: 200000 },
  { product_id: 'b', product_name: 'Chân váy fixture', original_price: 300000 }];
const outfit = { outfit_id: 'one', title: 'Fixture', total_price: 500000, items: [{ product_id: 'a' }, { product_id: 'b' }] };
const message = { products, outfits: [outfit], styling_state: { session_id: 'one' }, quick_replies: ['Xem bộ khác'] };

test('legacy messages keep their original product list', () => {
  assert.deepEqual(productGroups({ products }), [{ products }]);
  assert.deepEqual(productGroups({ content: 'old' }), [{ products: [] }]);
});
test('multiple outfits map to the correct product cards without a second flat group', () => {
  const groups = productGroups({ ...message, outfits: [outfit, { ...outfit, outfit_id: 'two', items: [{ product_id: 'b' }] }] });
  assert.equal(groups.length, 2);
  assert.deepEqual(groups[1].products, [products[1]]);
});
test('duplicate and unknown product references do not render cards', () => {
  const groups = productGroups({ ...message, outfits: [{ ...outfit, items: [{ product_id: 'a' }, { product_id: 'a' }, { product_id: 'unknown' }] }] });
  assert.equal(groups[0].products.length, 1);
});
test('save/read/reload restores outfit groups and state from the versioned DB content', () => {
  const stored = encodeStyling('Lời đáp', stylingMetadata(message), 'ai');
  const reloaded = decodeStyling(stored, 'ai');
  assert.equal(reloaded.content, 'Lời đáp');
  assert.deepEqual(reloaded.outfits[0].items, message.outfits[0].items);
  assert.equal(reloaded.outfits[0].total_price, message.outfits[0].total_price);
  assert.equal(productGroups(reloaded)[0].products.length, 2);
  assert.equal(reloaded.styling_state.session_id, 'one');
  assert.ok(!reloaded.content.includes('selene_styling'));
});
test('plain legacy and staff messages are unchanged', () => {
  assert.deepEqual(decodeStyling('old', 'ai'), { content: 'old' });
  assert.equal(encodeStyling('staff', message, 'staff'), 'staff');
});
test('malformed metadata is dropped without hiding reply text', () => {
  const stored = JSON.stringify({ selene_styling_v1: true, text: 'Hello', metadata: { outfits: [{ items: [{ product_id: 'fake' }] }] } });
  assert.deepEqual(decodeStyling(stored, 'ai'), { content: 'Hello' });
});
test('state does not leak between sessions or after unrelated bot replies', () => {
  const history = [{ ...message, sender_type: 'ai' }];
  assert.equal(latestStylingState(history, 'two'), null);
  assert.equal(latestStylingState(history, 'one').session_id, 'one');
  assert.equal(latestStylingState([...history, { sender_type: 'ai', content: 'new search' }], 'one'), null);
});
test('guest localStorage JSON round trip retains grouping', () => {
  assert.deepEqual(productGroups(JSON.parse(JSON.stringify(message))), productGroups(message));
});
test('image bytes are never persisted in styling metadata', () => {
  assert.equal(encodeStyling('reply', { ...message, styling_state: { image: 'data:image/jpeg;base64,abcd' } }, 'ai'), 'reply');
});
