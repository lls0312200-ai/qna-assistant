"""Vercel ASGI entrypoint with PostgreSQL persistence."""

import base64
from functools import lru_cache
import os
from pathlib import Path
import tempfile
import threading

from fastapi import FastAPI
from starlette.concurrency import run_in_threadpool

from app import create_app
from customer_portal import install_moru_faq
from postgres_store import PostgresStore


_initialization_lock = threading.Lock()


@lru_cache(maxsize=1)
def build_app():
    store = PostgresStore(os.environ['DATABASE_URL'], os.environ['DATABASE_URL_UNPOOLED'])
    key = base64.urlsafe_b64decode(os.environ['QNA_MASTER_KEY'])
    if len(key) != 32:
        raise RuntimeError('QNA_MASTER_KEY must encode 32 bytes.')
    hosts = {
        os.environ.get('VERCEL_URL'),
        os.environ.get('VERCEL_PROJECT_PRODUCTION_URL'),
        os.environ.get('QNA_PUBLIC_HOST'),
    } - {None, ''}
    if not hosts:
        raise RuntimeError('Set QNA_PUBLIC_HOST to the public hostname.')
    data_dir = Path(tempfile.gettempdir()) / 'qna-assistant-cache'
    with store.initialize():
        service = create_app(
            data_dir, scheduler=False, store=store, master_key=key,
            allowed_hosts=sorted(hosts), setup_token=os.environ['QNA_SETUP_TOKEN'],
            cron_secret=os.environ['CRON_SECRET'],
        )
        engine = service.state.runtime.engine
        if not engine.settings().get('rules_version'):
            engine.update_settings({'reply_rules': {
                'tone': '정중한 한국어 존댓말',
                'exception_policy': '아이템 조건이나 적용 모드가 불분명하면 담당자가 패치와 게임 모드를 확인한 뒤 안내합니다.',
            }}, 'MORU 운영 초기 설정')
        install_moru_faq(engine, 'MORU 패치 FAQ')
        return service


def get_application():
    with _initialization_lock:
        return build_app()


async def serve(scope, receive, send):
    inner = await run_in_threadpool(get_application)
    await inner(scope, receive, send)


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.mount('/', serve)
