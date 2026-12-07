"""Read-only provider check: no DB/Qdrant writes, no user memory persistence."""
import argparse
import asyncio
import json
import sys
import time
import base64
import mimetypes
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parents[1] / '.env', override=False)
from app.clients.llm_client import LLMClient
from app.clients.embedding_client import EmbeddingClient
from app.clients.qdrant_client import QdrantStoreClient
from app.schemas.context import PipelineContext
from app.schemas.chat import ChatImageItem
from app.workers.rewrite_worker import RewriteWorker
from app.workers.retrieval_worker import RetrievalWorker
from app.workers.response_worker import ResponseWorker


async def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--message', default='Phối bộ công sở dưới 800 nghìn')
    parser.add_argument('--image', help='Local clothing image, passed through backend MIME/base64 validation')
    parser.add_argument('--anchor-id', help='Existing catalog product ID, verified against inventory')
    parser.add_argument('--followup', help='Optional second turn using only the state from the first result')
    args=parser.parse_args()
    started=time.monotonic()
    model=LLMClient()
    retrieval=RetrievalWorker(EmbeddingClient(), QdrantStoreClient())
    images=[]
    if args.image:
        image=ChatImageItem(data=base64.b64encode(Path(args.image).read_bytes()).decode(),mime_type=mimetypes.guess_type(args.image)[0] or 'image/jpeg')
        images=[image.model_dump()]
    state=None
    for index,message in enumerate([args.message]+([args.followup] if args.followup else [])):
        started=time.monotonic()
        c=PipelineContext(original_message=message,session_id='read-only-demo',styling_state=state,
            anchor_product_id=args.anchor_id if index==0 else None, images=images if index==0 else [])
        c=await RewriteWorker(model).run(c)
        c=await retrieval.run(c)
        c=await ResponseWorker(model).run(c)
        state=c.styling_state
        print(json.dumps({'turn':index+1,'intent':c.conversation_intent,'source':c.source,'outfits':len(c.outfits),
            'anchor':state.anchor.model_dump() if state and state.anchor else None,
            'products':[p.product_id for p in c.retrieved_items], 'totals':[o.total_price for o in c.outfits],
            'reply':c.reply,'seconds':round(time.monotonic()-started,2)},ensure_ascii=True),flush=True)

if __name__=='__main__': asyncio.run(main())
