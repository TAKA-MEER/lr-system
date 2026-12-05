import logging
from contextlib import asynccontextmanager

import yaml
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from api.routes import router as api_router
from api.websocket import configure as configure_sessions
from api.websocket import router as ws_router
from stt.transcriber import Transcriber

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


def load_config() -> dict:
    with open("config/settings.yaml", "r") as f:
        return yaml.safe_load(f)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 起動時: STTモデルをロード
    cfg = load_config()
    logger.info("STTモデルを初期化中...")
    transcriber = Transcriber(
        model_size=cfg["stt"]["model_size"],
        device=cfg["stt"]["device"],
        compute_type=cfg["stt"]["compute_type"],
    )
    app.state.transcriber = transcriber
    app.state.config = cfg
    app.state.generating = False
    configure_sessions(cfg)
    logger.info("STTモデルの初期化完了")
    yield
    # 終了時: VRAMを解放
    logger.info("STTモデルを解放中...")
    transcriber.unload()


app = FastAPI(title="お立会試験議事録システム", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(ws_router)
app.include_router(api_router, prefix="/api")

class NoCacheStaticFiles(StaticFiles):
    """画面のファイルをブラウザにキャッシュさせない。

    以前 localhost:8000 で別のアプリを開いていたブラウザは、そのページのキャッシュを持ったまま
    If-Modified-Since 付きで問い合わせてくる。index.html の更新日時の方が古いと 304 が返り、
    別アプリの画面が表示され続けるため、常に 200 で最新のファイルを返す。
    """

    def is_not_modified(self, response_headers, request_headers) -> bool:
        return False

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-store"
        return response


# 静的ファイル（index.html等）を最後にマウント
app.mount("/", NoCacheStaticFiles(directory="static", html=True), name="static")
