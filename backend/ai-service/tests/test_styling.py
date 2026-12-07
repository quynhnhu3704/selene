"""Offline tests: fixtures are synthetic and are NEVER written to a database."""
import asyncio
import base64
import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from app.schemas.chat import ChatRequest, ChatImageItem, ChatResponseData
from app.schemas.context import PipelineContext, UserPreferenceProfile
from app.schemas.styling import Anchor, Garment, StylingPlan, StylingState
from app.services.styling_rules import load_knowledge, validate_dataset, import_dataset, score_rules, Trend
from app.services.styling_planner import slots_for, try_plan, garment_from_text
from app.services.outfit_composer import verified_product, compose, roles_valid
from app.services.styling_retrieval import retrieve_styling, fetch_inventory
from app.services.styling_response import respond_styling
from app.services.chat_pipeline import ChatPipeline
from app.workers.rewrite_worker import RewriteWorker
from app.workers.retrieval_worker import RetrievalWorker
from app.workers.response_worker import ResponseWorker


def product(pid='shirt', name='Áo sơ mi trơn', color='Trắng', price=200000, **changes):
    row = dict(product_id=pid, product_name=name, description='công sở phom ôm cotton',
        status='active', categories={'name':name, 'status':'active'}, brands={'name':'Fixture'},
        image_urls=['https://example.com/fixture.jpg'], original_price=price, discount_price=None,
        product_variants=[dict(variant_id=pid+'-v',color=color,size='4',status='active',stock_quantity=2)])
    return {**row, **changes}


def llm(configured=False, result=None):
    return SimpleNamespace(is_configured=lambda:configured, generate=AsyncMock(return_value=result))


def context(text, **kw):
    return PipelineContext(original_message=text, session_id='one', **kw)


def trend(**kw):
    today = date.today()
    return Trend(**{**dict(trend_id='test-only',name='Fixture trend, not a verified current claim',
        year=today.year, valid_from=today-timedelta(days=2), valid_until=today+timedelta(days=2),
        verified_at=today,source_title='Fixture source',source_url='https://example.com/fixture',
        preferred_pairings=['ao','chan_vay'],preferred_colors=['trắng']),**kw})


class RoutingTests(unittest.IsolatedAsyncioTestCase):
    async def test_image_styling(self):
        c=context('phối đi làm',images=[{'data':'fixture','mime_type':'image/jpeg'}])
        model=llm(True, json.dumps(dict(garment_type='ao',colors=['kem'],confidence=.9)))
        await RewriteWorker(model).run(c)
        self.assertEqual(c.conversation_intent,'styling')
        self.assertEqual(c.styling_plan.anchor.source,'customer')
        self.assertEqual(model.generate.await_count,1)

    async def test_similar_image(self):
        c=context('shop có mẫu giống này không',images=[{'data':'fixture'}])
        await RewriteWorker(llm(True,'{"intent":"new_search","queries":["áo trắng"]}')).run(c)
        self.assertEqual(c.conversation_intent,'new_search')

    async def test_compare_images(self):
        c=context('so sánh hai bộ',images=[{'data':'1'},{'data':'2'}])
        await RewriteWorker(llm(True,'{"intent":"compare","queries":[]}')).run(c)
        self.assertEqual(c.conversation_intent,'compare')

    async def test_image_only(self):
        pipeline=ChatPipeline(Mock(),Mock(),Mock())
        image=ChatImageItem(data=base64.b64encode(b'\xff\xd8\xfffixture').decode())
        response=await pipeline.execute(ChatRequest(images=[image]))
        self.assertEqual(response.source,'image-intent')
        self.assertEqual(len(response.quick_replies),2)
        pipeline.retrieval_worker.run.assert_not_called()

    async def test_text_styling(self):
        c=context('phối bộ công sở dưới 800 nghìn')
        await RewriteWorker(llm()).run(c)
        self.assertEqual(c.styling_plan.budget,800000)
        self.assertEqual(len(c.styling_plan.slots),2)

    async def test_accessory(self):
        c=context('Gợi ý phụ kiện cho váy')
        await RewriteWorker(llm()).run(c)
        self.assertTrue(c.is_accessory_request)
        self.assertNotEqual(c.conversation_intent,'styling')

    async def test_handoff(self):
        c=context('Đặt mua mẫu này')
        await RewriteWorker(llm()).run(c)
        self.assertTrue(c.handoff_to_staff)

    async def test_thanks(self):
        c=context('Cảm ơn shop')
        await RewriteWorker(llm()).run(c)
        self.assertEqual(c.conversation_intent,'chitchat')

    async def test_invalid_vision_json(self):
        c=context('phối đi làm',images=[{'data':'fixture'}])
        await RewriteWorker(llm(True,'garbage')).run(c)
        self.assertTrue(c.styling_plan.question)
        self.assertIsNone(c.styling_plan.anchor)

    async def test_vision_timeout(self):
        model=llm(True)
        model.generate.side_effect=asyncio.TimeoutError
        c=context('phối đồ',images=[{'data':'fixture'}])
        await RewriteWorker(model).run(c)
        self.assertTrue(c.styling_plan.question)

    async def test_ambiguous_image(self):
        c=context('phối đi làm',images=[{'data':'fixture'}])
        await RewriteWorker(llm(True,'{"ambiguous":true}')).run(c)
        self.assertIn('món nào',c.styling_plan.question)

    async def test_no_month_climate_assumption(self):
        c=context('Phối đồ theo trend hiện tại')
        await RewriteWorker(llm()).run(c)
        self.assertEqual(c.styling_plan.climate,'')

    async def test_vision_cannot_switch_requested_anchor(self):
        c=context('Phối với áo trong ảnh',images=[{'data':'fixture'}])
        await RewriteWorker(llm(True,'{"garment_type":"chan_vay","confidence":0.99}')).run(c)
        self.assertIsNone(c.styling_plan.anchor)
        self.assertTrue(c.styling_plan.question)

    async def test_vision_material_is_always_uncertain(self):
        c=context('Phối với áo trong ảnh',images=[{'data':'fixture'}])
        await RewriteWorker(llm(True,'{"garment_type":"ao","colors":["trang"],"confidence":0.9,"material_uncertain":false}')).run(c)
        self.assertTrue(c.styling_plan.anchor.garment.material_uncertain)
        self.assertEqual(c.styling_plan.anchor.garment.colors,['Trắng'])


class RuleTests(unittest.TestCase):
    def setUp(self):
        self.rules,_=load_knowledge()
        self.plan=StylingPlan(session_id='one')

    def test_top_skirt(self): self.assertTrue(roles_valid(['ao','chan_vay']))
    def test_top_trousers(self): self.assertTrue(roles_valid(['ao','quan_dai']))
    def test_dress_no_skirt(self): self.assertFalse(roles_valid(['dam','chan_vay']))
    def test_set_complete(self):
        self.assertTrue(roles_valid(['set_bo']))
        self.assertEqual(slots_for(Anchor(garment=Garment(garment_type='set_bo'))),[])
    def test_double_bottom(self): self.assertFalse(roles_valid(['ao','chan_vay','quan_dai']))
    def test_neutral_colors(self):
        score,ids,_,_=score_rules([Garment(garment_type='ao',colors=['trắng']),Garment(garment_type='chan_vay',colors=['đen'])],self.plan,self.rules,[])
        self.assertIn('neutral',ids)
        self.assertGreater(score,0)
    def test_excessive_accents(self):
        _,ids,_,_=score_rules([Garment(colors=[c]) for c in ['đỏ','vàng','tím']],self.plan,self.rules,[])
        self.assertIn('accents-limit',ids)
    def test_unknown_no_color_bonus(self):
        _,ids,_,_=score_rules([Garment(),Garment()],self.plan,self.rules,[])
        self.assertNotIn('neutral',ids)
    def test_invalid_schema(self):
        with self.assertRaises(ValueError): validate_dataset([{'rule_id':'bad'}],'rules')
    def test_duplicate_rule(self):
        row=self.rules[0].model_dump()
        with self.assertRaisesRegex(ValueError,'Duplicate'): validate_dataset([row,row],'rules')
    def test_invalid_type(self):
        row=self.rules[0].model_dump(); row['anchor_types']=['shoes']
        with self.assertRaises(ValueError): validate_dataset([row],'rules')
    def test_invalid_weight(self):
        row=self.rules[0].model_dump(); row['weight']=float('nan')
        with self.assertRaises(ValueError): validate_dataset([row],'rules')
    def test_external_rules_fallback(self):
        rules,_=load_knowledge('missing-fixture.json')
        self.assertEqual(len(rules),len(self.rules))
    def test_classify_coat(self): self.assertEqual(garment_from_text('Áo vest nữ').garment_type,'ao_khoac')
    def test_classify_skirt(self): self.assertEqual(garment_from_text('Chân váy midi').garment_type,'chan_vay')


class TrendTests(unittest.TestCase):
    def setUp(self):
        self.g=[Garment(garment_type='ao',colors=['trắng']),Garment(garment_type='chan_vay',colors=['đen'])]
        self.plan=StylingPlan(session_id='one')
    def test_active(self): self.assertEqual(score_rules(self.g,self.plan,[],[trend()])[2],['test-only'])
    def test_expired(self):
        t=trend(valid_from=date.today()-timedelta(days=4),valid_until=date.today()-timedelta(days=1))
        self.assertEqual(score_rules(self.g,self.plan,[],[t])[2],[])
    def test_no_source(self):
        with self.assertRaises(ValueError): trend(source_url='')
    def test_no_inventory_match(self):
        self.assertEqual(score_rules([self.g[0]],self.plan,[],[trend()])[2],[])
    def test_customer_wins(self):
        self.plan.colors=['đỏ']
        self.assertEqual(score_rules(self.g,self.plan,[],[trend()])[2],[])
    def test_atomic_failure(self):
        with tempfile.TemporaryDirectory() as d:
            source,target=Path(d)/'bad.json',Path(d)/'old.json'
            source.write_text('[{}]'); target.write_text('[]')
            with self.assertRaises(ValueError): import_dataset(source,target,'trends')
            self.assertEqual(target.read_text(),'[]')
    def test_import_expiry(self):
        with tempfile.TemporaryDirectory() as d:
            source,target=Path(d)/'in.json',Path(d)/'out.json'
            t=trend(valid_from=date.today()-timedelta(days=4),valid_until=date.today()-timedelta(days=1))
            source.write_text(json.dumps([t.model_dump(mode='json')]))
            self.assertEqual(import_dataset(source,target,'trends'),0)
    def test_future_verification(self):
        with self.assertRaises(ValueError): trend(verified_at=date.today()+timedelta(days=1))


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.plan=StylingPlan(session_id='one')
        self.rules,_=load_knowledge()
    def test_inactive_product(self): self.assertIsNone(verified_product(product(status='inactive'),self.plan))
    def test_inactive_category(self): self.assertIsNone(verified_product(product(categories={'status':'inactive'}),self.plan))
    def test_no_active_variant(self):
        row=product(); row['product_variants'][0]['status']='inactive'
        self.assertIsNone(verified_product(row,self.plan))
    def test_zero_stock(self):
        row=product(); row['product_variants'][0]['stock_quantity']=0
        self.assertIsNone(verified_product(row,self.plan))
    def test_same_variant_color_size(self):
        row=product(color='Đen'); row['product_variants'].append(dict(variant_id='v2',color='Trắng',size='6',status='active',stock_quantity=3))
        self.plan.colors=['trắng']; self.plan.size='4'
        self.assertIsNone(verified_product(row,self.plan))
    def test_current_price(self):
        self.assertEqual(verified_product(product(price=123000),self.plan)[3],123000)
    def test_unknown_price_rejected(self):
        self.assertIsNone(verified_product(product(price=None),self.plan))
    def test_no_duplicate_ids(self):
        v={'shirt':verified_product(product(),self.plan)}
        self.assertEqual(compose(self.plan,[['shirt'],['shirt']],v,self.rules,[]),[])
    def test_customer_price_not_counted(self):
        self.plan.anchor=Anchor(garment=Garment(garment_type='ao'))
        v={'skirt':verified_product(product('skirt','Chân váy midi','Đen'),self.plan)}
        o=compose(self.plan,[['skirt']],v,self.rules,[])
        self.assertEqual(o[0].total_price,200000)
    def test_hard_budget(self):
        self.plan.budget=300000
        v={p[0]:verified_product(product(*p),self.plan) for p in [('shirt','Áo'),('skirt','Chân váy')]}
        self.assertEqual(compose(self.plan,[['shirt'],['skirt']],v,self.rules,[]),[])
    def test_missing_slot(self):
        self.assertEqual(compose(self.plan,[[]],{},self.rules,[]),[])
    def test_diverse_outfits(self):
        self.plan.anchor=Anchor(garment=Garment(garment_type='ao'))
        v={pid:verified_product(product(pid,'Chân váy',color),self.plan) for pid,color in [('a','Đen'),('b','Đen'),('c','Hồng')]}
        result=compose(self.plan,[list(v)],v,self.rules,[])
        self.assertEqual(len(result),2)
    def test_bounded_beam(self):
        v={str(i):verified_product(product(str(i),'Áo' if i<50 else 'Chân váy'),self.plan) for i in range(100)}
        result=compose(self.plan,[list(v)[:50],list(v)[50:]],v,self.rules,[],beam_width=4)
        self.assertLessEqual(len(result),3)
    def test_negative_color(self):
        self.plan.avoided_colors=['đỏ']
        self.assertIsNone(verified_product(product(color='Đỏ'),self.plan))


class ConversationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.plan=StylingPlan(session_id='one',anchor=Anchor(source='shop',product_id='shirt',garment=Garment(garment_type='ao')))
        rules,_=load_knowledge()
        v={pid:verified_product(product(pid,name),self.plan) for pid,name in [('shirt','Áo'),('skirt','Chân váy')]}
        outfits=compose(self.plan,[['skirt']],v,rules,[])
        self.state=StylingState(session_id='one',anchor=self.plan.anchor,outfits=outfits)
    async def test_keep_top_replace_skirt(self):
        c=context('Giữ áo, thay chân váy khác',styling_state=self.state)
        await try_plan(c,llm())
        self.assertEqual(c.styling_plan.anchor.product_id,'shirt')
        self.assertEqual(c.styling_plan.slots,[['chan_vay']])
        self.assertIn('skirt',c.styling_plan.excluded_ids)
    async def test_change_budget(self):
        c=context('Giảm tổng giá xuống dưới 700 nghìn',styling_state=self.state)
        await try_plan(c,llm()); self.assertEqual(c.styling_plan.budget,700000)
    async def test_change_style(self):
        c=context('Đổi sang phong cách trẻ trung',styling_state=self.state)
        await try_plan(c,llm()); self.assertEqual(c.styling_plan.styles,['nang_dong'])
    async def test_keep_anchor(self):
        c=context('Tông màu tối hơn',styling_state=self.state)
        await try_plan(c,llm()); self.assertEqual(c.styling_plan.anchor.product_id,'shirt')
    async def test_switch_to_trousers_keeps_anchor(self):
        c=context('Phối với quần',styling_state=self.state)
        await try_plan(c,llm())
        self.assertEqual(c.styling_plan.anchor.product_id,'shirt')
        self.assertEqual(c.styling_plan.slots,[['quan_dai']])
    async def test_explicit_replace_anchor(self):
        c=context('Đổi áo khác',styling_state=self.state)
        await try_plan(c,llm())
        self.assertIsNone(c.styling_plan.anchor)
        self.assertEqual(c.styling_plan.pinned_ids,['skirt'])
        self.assertIn('shirt',c.styling_plan.excluded_ids)
    async def test_second_outfit_explanation(self):
        self.state.outfits.append(self.state.outfits[0].model_copy(update={'outfit_id':'two'}))
        c=context('Bộ thứ hai phù hợp đi làm không?',styling_state=self.state)
        await try_plan(c,llm())
        self.assertEqual(c.styling_plan.action,'explain')
        self.assertEqual(c.styling_plan.slots,[])
        self.assertEqual(c.styling_plan.selected_index,1)
    async def test_remove_outer(self):
        from app.schemas.styling import OutfitItem
        self.state.outfits[0].items.append(OutfitItem(product_id='coat',role='ao_khoac'))
        c=context('Bỏ áo khoác đi',styling_state=self.state)
        await try_plan(c,llm())
        self.assertNotIn('coat',c.styling_plan.pinned_ids)
        self.assertEqual(c.styling_plan.slots,[])
    async def test_session_isolation(self):
        c=PipelineContext(original_message='Tông màu tối hơn',session_id='two',styling_state=self.state)
        self.assertFalse(await try_plan(c,llm()))
    async def test_response_does_not_filter_names(self):
        c=context('phối đồ',styling_plan=self.plan,outfits=self.state.outfits)
        c.retrieved_items=[verified_product(product(),self.plan)[0]]
        await respond_styling(c,llm(True,'{"reasons":{}}'))
        self.assertEqual(len(c.retrieved_items),1)
    async def test_llm_cannot_add_fake_product(self):
        c=context('phối đồ',styling_plan=self.plan,outfits=self.state.outfits)
        await respond_styling(c,llm(True,'{"reply":"BUY FAKE SKU", "products":["fake"]}'))
        self.assertNotIn('FAKE',c.reply)
        self.assertNotIn('fake',str(c.outfits))
    async def test_response_llm_failure(self):
        model=llm(True); model.generate.side_effect=RuntimeError('offline')
        c=context('phối đồ',styling_plan=self.plan,outfits=self.state.outfits)
        await respond_styling(c,model)
        self.assertTrue(c.reply); self.assertEqual(c.source,'styling-rules')
    async def test_inventory_failure(self):
        c=context('phối đồ',styling_plan=self.plan)
        with patch('app.services.styling_retrieval.fetch_inventory',AsyncMock(side_effect=RuntimeError())):
            await retrieve_styling(Mock(),c)
        self.assertEqual(c.outfits,[]); self.assertIn('chưa xác minh',c.styling_notice)
    async def test_batch_inventory(self):
        worker=Mock(); chain=worker._product_supabase.table.return_value.select.return_value.in_.return_value
        chain.execute.return_value=SimpleNamespace(data=[product()])
        rows=await fetch_inventory(worker,['shirt','shirt'])
        self.assertIn('shirt',rows); chain.execute.assert_called_once()
    async def test_multislot_rag_and_fresh_inventory(self):
        plan=StylingPlan(session_id='one',slots=[['ao'],['chan_vay']])
        c=context('phối đồ',styling_plan=plan,conversation_intent='styling')
        rows=[product('shirt','Áo'),product('skirt','Chân váy','Đen')]
        worker=SimpleNamespace(embedding_client=SimpleNamespace(embed_batch=AsyncMock(return_value=[[1],[2]])),
            qdrant_client=SimpleNamespace(search=Mock(side_effect=lambda **kw:[{'id':r['product_id'],'score':.8,'payload':r} for r in rows])))
        with patch('app.services.styling_retrieval.fetch_inventory',AsyncMock(side_effect=lambda _,ids:{r['product_id']:r for r in rows if r['product_id'] in ids})):
            await retrieve_styling(worker,c)
        self.assertEqual(len(c.outfits),1)
        self.assertEqual(c.outfits[0].total_price,400000)
        worker.embedding_client.embed_batch.assert_awaited_once()


class RegressionTests(unittest.IsolatedAsyncioTestCase):
    async def test_normal_search(self):
        c=context('Cho xem áo sơ mi trắng')
        await RewriteWorker(llm()).run(c)
        self.assertEqual(c.conversation_intent,'new_search'); self.assertIsNone(c.styling_plan)
    async def test_size(self):
        c=context('Bảng size bên shop')
        await RewriteWorker(llm()).run(c)
        self.assertEqual(c.clarify_topic,'size_guide')
    async def test_accessory_response(self):
        c=context('Gợi ý phụ kiện cho váy')
        await RewriteWorker(llm()).run(c); await ResponseWorker(llm()).run(c)
        self.assertIn('phụ kiện',c.reply); self.assertEqual(c.outfits,[])
    async def test_pipeline_chitchat_no_retrieval(self):
        retrieval=SimpleNamespace(run=AsyncMock())
        p=ChatPipeline(RewriteWorker(llm()),retrieval,ResponseWorker(llm()))
        response=await p.execute(ChatRequest(message='Cảm ơn shop'))
        retrieval.run.assert_not_called(); self.assertEqual(response.outfits,[])
    async def test_handoff_response(self):
        c=context('Đặt mua mẫu này')
        await RewriteWorker(llm()).run(c); await ResponseWorker(llm()).run(c)
        self.assertEqual(c.source,'handoff'); self.assertTrue(c.handoff_to_staff)
    def test_legacy_contract(self):
        data=ChatResponseData(reply='ok',rewritten_query='',source='test')
        self.assertEqual(data.outfits,[])
    def test_bad_base64(self):
        with self.assertRaises(ValueError): ChatImageItem(data='!!!!')
    def test_wrong_mime(self):
        with self.assertRaises(ValueError): ChatImageItem(data=base64.b64encode(b'not an image').decode())
    def test_svg_rejected(self):
        with self.assertRaises(ValueError): ChatImageItem(data=base64.b64encode(b'<svg/>').decode(),mime_type='image/svg+xml')


if __name__ == '__main__': unittest.main()
