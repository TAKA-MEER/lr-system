import logging
import os
import subprocess
import threading
import time
from dataclasses import dataclass

import numpy as np
import torch
from faster_whisper import WhisperModel
from faster_whisper.utils import download_model


logger = logging.getLogger(__name__)

SAMPLE_RATE = 16000
EBML_MAGIC = b"\x1a\x45\xdf\xa3"


@dataclass
class Segment:
    start: float  # チャンク先頭からの秒
    end: float
    text: str


class StreamDecoder:
    """1本のWebSocket接続(=1つのMediaRecorder)のWebM/Opusチャンク列を16kHzモノラルPCMに変換する。

    接続ごとにffmpegを1つ起動し続け、届いたチャンクを順にそのまま流し込む。MediaRecorderの
    5秒ごとのチャンクはWebMの区切り(Cluster)と揃っておらず、以前のようにチャンクごとに
    「ヘッダー+チャンク」を別々に変換すると、実機で約3%のチャンクが変換に失敗して5秒が丸ごと消え、
    成功したチャンクも境目の音声が欠けていた。続けて流し込めば区切りに関係なく欠けずに変換できる。

    decode() はそれまでに変換できたPCMを返す(チャンクの最後の一部は次の呼び出しに回ることがある)。
    まだ出力が無ければ長さ0の配列、変換できない状態(ヘッダー無し・ffmpeg停止)なら None を返す。
    チャンクが新しいWebMヘッダーで始まっていれば(録音のやり直し等)、ffmpegを起動し直す。
    """

    OUTPUT_IDLE_SEC = 0.1   # 出力がこの時間止まったら、そのチャンクの変換は終わったとみなす
    OUTPUT_MAX_WAIT_SEC = 1.5

    def __init__(self, label: str = ""):
        self.label = label
        self._proc: subprocess.Popen | None = None
        self._buf = bytearray()
        self._lock = threading.Lock()

    def _start(self):
        self.close()
        self._buf = bytearray()
        self._proc = subprocess.Popen(
            ["ffmpeg", "-loglevel", "error", "-probesize", "32", "-analyzeduration", "0", "-fflags", "nobuffer",
             "-i", "pipe:0", "-ar", str(SAMPLE_RATE), "-ac", "1", "-f", "s16le", "-flush_packets", "1", "pipe:1"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0,
        )
        proc, buf = self._proc, self._buf
        threading.Thread(target=self._read_stdout, args=(proc, buf), daemon=True).start()
        threading.Thread(target=self._read_stderr, args=(proc,), daemon=True).start()

    def _read_stdout(self, proc: subprocess.Popen, buf: bytearray):
        while True:
            b = os.read(proc.stdout.fileno(), 65536)
            if not b:
                return
            with self._lock:
                buf.extend(b)

    def _read_stderr(self, proc: subprocess.Popen):
        for line in proc.stderr:
            if getattr(proc, "closing", False):  # 停止時に途中で切れたデータについての警告は出さない
                continue
            logger.warning(f"[{self.label}] ffmpeg: {line.decode(errors='replace').strip()[:300]}")

    def _take(self) -> np.ndarray:
        with self._lock:
            n = len(self._buf) // 2 * 2
            out = bytes(self._buf[:n])
            del self._buf[:n]
        return np.frombuffer(out, dtype=np.int16)

    def decode(self, chunk: bytes) -> np.ndarray | None:
        if chunk.startswith(EBML_MAGIC):
            if self._proc is not None:
                logger.info(f"[{self.label}] 新しいWebMヘッダーを検出(録音の再開始)")
            self._start()
        elif self._proc is None:
            logger.warning(f"[{self.label}] ヘッダーのないチャンクを受信(先頭チャンクを取りこぼした可能性)")
            return None
        proc = self._proc
        try:
            proc.stdin.write(chunk)
        except (BrokenPipeError, OSError):
            logger.warning(f"[{self.label}] ffmpegが停止しています(returncode={proc.poll()})")
            pcm = self._take()
            self.close()
            return pcm if len(pcm) else None

        # このチャンクの変換結果が出そろうまで待つ(出力が OUTPUT_IDLE_SEC 止まるまで)
        t0 = time.time()
        last = -1
        while time.time() - t0 < self.OUTPUT_MAX_WAIT_SEC:
            time.sleep(0.05)
            with self._lock:
                cur = len(self._buf)
            if cur == last and cur > 0 and time.time() - t0 >= self.OUTPUT_IDLE_SEC:
                break
            last = cur
        return self._take()

    def close(self):
        proc, self._proc = self._proc, None
        if proc is None:
            return
        proc.closing = True
        try:
            proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            proc.kill()


CUT_MIN_GAP_MS = 250  # これ以上の無音を「話の切れ目」とみなす


def find_cut(pcm: np.ndarray, vad_threshold: float = 0.3) -> int:
    """文字起こしに回す長さ(サンプル数)を、話の切れ目(無音)で決める。

    5秒ちょうどで切ると単語・数字の途中で切れ(「342」が「…7倍」「42」に、「62度」が「60℃」「2度」に分かれる)、
    切れた箇所でWhisperが同じ言葉を繰り返すこともあった。末尾で話し続けていれば、最後の無音の位置で切り、
    残りは次のチャンクと合わせて文字起こしする。
    - 末尾が無音(または全体が無音): 全体を返す
    - 末尾で話し続けていて、途中に無音がある: 最後の無音の中央
    - 途中に無音が無い: 0(全体を次に回す。呼び出し側で長さの上限を設ける)
    """
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    audio = pcm.astype(np.float32) / 32768.0
    ts = get_speech_timestamps(audio, VadOptions(threshold=vad_threshold, min_speech_duration_ms=100,
                                                 min_silence_duration_ms=CUT_MIN_GAP_MS, speech_pad_ms=0))
    n = len(pcm)
    gap = SAMPLE_RATE * CUT_MIN_GAP_MS // 1000
    if not ts or n - ts[-1]["end"] >= gap:
        return n
    if len(ts) >= 2:
        return (ts[-2]["end"] + ts[-1]["start"]) // 2
    return 0


# Whisperが雑音・無音から作りやすい定型文(学習データの動画字幕に由来するもの)。
# 第2期試験で、工場騒音だけの区間から10分あたり600〜2400文字がこれらで埋まることを確認した
HALLUCINATION_PHRASES = ("ご視聴ありがとうございました", "チャンネル登録", "高評価", "おやすみなさい",
                         "字幕は", "お疲れ様でした。ご視聴")


def _is_hallucination(seg, text: str) -> bool:
    if any(p in text for p in HALLUCINATION_PHRASES) and len(text) <= 40:
        return True
    # 発話が無い可能性が高く、かつ認識の確信度も低いセグメント
    if seg.no_speech_prob > 0.6 and seg.avg_logprob < -0.8:
        return True
    # 同じ文字列の繰り返し(圧縮率が高い)
    if seg.compression_ratio > 2.4:
        return True
    return False


def rms(pcm: np.ndarray | None) -> float:
    """音量レベル(int16スケールのRMS)。BT画面の音量メーター表示用"""
    if pcm is None or len(pcm) == 0:
        return 0.0
    x = pcm.astype(np.float32)
    return float(np.sqrt(np.mean(x ** 2)))


class Transcriber:
    def __init__(self, model_size: str = "large-v3", device: str = "cuda", compute_type: str = "float16"):
        self._model_size = model_size
        self._device = device
        self._compute_type = compute_type
        self.model: WhisperModel | None = None
        self.filter_hallucination = True
        self._load()

    @property
    def is_loaded(self) -> bool:
        return self.model is not None

    def load(self):
        """STTモデルをVRAMにロードする。既にロード済みなら何もしない。"""
        if self.is_loaded:
            return
        self._load()

    def _load(self):
        logger.info(f"faster-whisper [{self._model_size}] をロード中...")
        self.model = WhisperModel(self._resolve_model_path(), device=self._device, compute_type=self._compute_type)
        logger.info("faster-whisper ロード完了")

    def _resolve_model_path(self) -> str:
        """モデルはローカルキャッシュ(HF_HOME)から読む。無い場合(新しいPCの初回起動)だけダウンロードする。"""
        try:
            return download_model(self._model_size, local_files_only=True)
        except Exception as e:
            logger.warning(
                f"faster-whisper [{self._model_size}] がローカルに無いためダウンロードします"
                f"(初回のみ。large-v3は約3GB、要インターネット接続): {type(e).__name__}"
            )
            return download_model(self._model_size)

    def unload(self):
        """VRAMを解放する(LLM処理前に呼ぶ)。既に未ロードなら何もしない。"""
        if not self.is_loaded:
            return
        self.model = None
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        logger.info("STTモデルをVRAMから解放しました")

    def transcribe_pcm(self, pcm: np.ndarray, vad_filter: bool = True, vad_params: dict | None = None,
                       initial_prompt: str | None = None) -> list[Segment]:
        """16kHz int16 PCM を文字起こしし、チャンク内の時刻付きセグメントを返す"""
        model = self.model
        if model is None:
            raise RuntimeError("STTモデルが読み込まれていません")
        audio = pcm.astype(np.float32) / 32768.0
        segments, info = model.transcribe(
            audio,
            language="ja",
            vad_filter=vad_filter,
            vad_parameters=vad_params or {"min_silence_duration_ms": 300, "speech_pad_ms": 300, "threshold": 0.3},
            beam_size=5,
            initial_prompt=initial_prompt or None,
            condition_on_previous_text=False,
        )
        out = []
        for s in segments:
            text = s.text.strip()
            if not text:
                continue
            if self.filter_hallucination and _is_hallucination(s, text):
                logger.info(f"  seg [{s.start:.1f}-{s.end:.1f}] 除外(ハルシネーションの疑い): {text[:40]} "
                            f"no_speech={s.no_speech_prob:.2f} logprob={s.avg_logprob:.2f}")
                continue
            out.append(Segment(s.start, s.end, text))
            logger.info(f"  seg [{s.start:.1f}-{s.end:.1f}]: {text[:80]}")
        return out

    # 旧インターフェース(試験スクリプト互換)。ヘッダーの扱いは呼び出し側の StreamDecoder に任せる
    _compat_decoder: StreamDecoder | None = None

    def transcribe_bytes(self, audio_bytes: bytes, vad_filter: bool = True, vad_params: dict | None = None) -> str:
        if self._compat_decoder is None:
            self._compat_decoder = StreamDecoder("compat")
        pcm = self._compat_decoder.decode(audio_bytes)
        if pcm is None:
            return ""
        return " ".join(s.text for s in self.transcribe_pcm(pcm, vad_filter, vad_params)).strip()

    def reset_compat_stream(self):
        if self._compat_decoder is not None:
            self._compat_decoder.close()
        self._compat_decoder = None
