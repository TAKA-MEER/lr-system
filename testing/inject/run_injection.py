"""
お立会試験シミュレーションのメインオーケストレーター。

流れ:
  1. minutes-appコンテナをrestart(Transcriber/_webm_headerとSpeakerDetectorの
     プロセス共有状態をクリアするため必須)し、起動完了を待つ
  2. セッションreset・meta登録(REST)
  3. internal_mix.wav / bt_mix.wav をWebM/Opusエンコード→Cluster境界で分割
  4. /ws/audio/internal と /ws/audio/bt に実時間ペースで同時注入
  5. /api/transcript のポーリングで文字起こしの安定を待つ
  6. /api/generate → /api/download で議事録xlsxを取得
  7. results/<run_id>/ に成果物一式を保存

使い方:
    .venv/Scripts/python.exe inject/run_injection.py [--run-id NAME] [--skip-restart]
    .venv/Scripts/python.exe inject/run_injection.py --run-id endurance_01 \
        --script scenario/script_endurance.yaml --expected scenario/expected_minutes_endurance.yaml \
        --audio-dir results/audio_endurance
"""
import argparse
import asyncio
import csv
import json
import logging
import random
import string
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import httpx
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ws_injector import prepare_chunks, run_injection_ws

TESTING_DIR = Path(__file__).resolve().parent.parent
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("run_injection")

GENERATE_TIMEOUT_SECONDS = 3600.0  # 長時間試験ではStage1チャンク数が多く、逐次LLM呼び出しの
                                    # 総時間が既定の600秒を超えうるため大きめに確保する


# ------------------------------------------------------------------
# リソース監視(VRAM/CPU/メモリの時系列記録)
# ------------------------------------------------------------------

def _docker_stats_row(container_name: str) -> dict | None:
    try:
        result = subprocess.run(
            ["docker", "stats", "--no-stream", "--format", "{{.CPUPerc}}\t{{.MemUsage}}", container_name],
            capture_output=True, timeout=15,
        )
        if result.returncode != 0:
            return None
        line = result.stdout.decode(errors="replace").strip()
        if not line:
            return None
        cpu_perc, mem_usage = line.split("\t", 1)
        return {"cpu_percent": cpu_perc.strip(), "mem_usage": mem_usage.strip()}
    except Exception:
        return None


def _nvidia_smi_row() -> dict | None:
    # shutil.which("nvidia-smi") はWindows環境で見つからないことがある(PATHEXT解決の問題)が、
    # subprocess.run自体はOSのPATH解決で普通に成功することがあるため、whichでは事前判定しない。
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, timeout=15,
        )
        if result.returncode != 0:
            return None
        line = result.stdout.decode(errors="replace").strip().splitlines()[0]
        used, total = [v.strip() for v in line.split(",")]
        return {"vram_used_mib": used, "vram_total_mib": total}
    except Exception:
        return None


def monitor_resources(run_dir: Path, container_names: list[str], stop_event: threading.Event, interval_sec: float = 60.0):
    """run_injection.py の実行中(注入〜/api/generate完了まで)、コンテナのCPU/メモリと
    GPU VRAM使用量を一定間隔でポーリングし、resource_timeline.csv に時系列で記録する。
    数時間規模の試験でVRAM/メモリの単調増加(リーク傾向)がないかを事後判定するためのもの。"""
    csv_path = run_dir / "resource_timeline.csv"
    fieldnames = ["elapsed_sec", "timestamp"]
    for name in container_names:
        fieldnames += [f"{name}_cpu_percent", f"{name}_mem_usage"]
    fieldnames += ["vram_used_mib", "vram_total_mib"]

    start = time.time()
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        f.flush()
        while not stop_event.is_set():
            row = {"elapsed_sec": round(time.time() - start, 1), "timestamp": datetime.now().isoformat()}
            for name in container_names:
                stats = _docker_stats_row(name) or {}
                row[f"{name}_cpu_percent"] = stats.get("cpu_percent", "")
                row[f"{name}_mem_usage"] = stats.get("mem_usage", "")
            gpu = _nvidia_smi_row() or {}
            row["vram_used_mib"] = gpu.get("vram_used_mib", "")
            row["vram_total_mib"] = gpu.get("vram_total_mib", "")
            writer.writerow(row)
            f.flush()
            stop_event.wait(interval_sec)
    logger.info(f"リソース監視を終了しました: {csv_path}")


def load_yaml(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def gen_session_id() -> str:
    return "".join(random.choices(string.ascii_lowercase + string.digits, k=8))


def unload_ollama_models_for_safety(ollama_base_url: str = "http://127.0.0.1:11434"):
    """注意: Windows側にも別のOllamaが11434番で動いている環境では、ホストの11434番は
    コンテナのOllamaではない。そのためコンテナ内の ollama コマンドで停止する。"""
    try:
        r = subprocess.run(["docker", "exec", "minutes-ollama", "ollama", "ps"], capture_output=True, timeout=30)
        for line in r.stdout.decode(errors="replace").splitlines()[1:]:
            if line.strip():
                name = line.split()[0]
                logger.info(f"Ollamaモデル {name} を事前アンロード中(docker exec)...")
                subprocess.run(["docker", "exec", "minutes-ollama", "ollama", "stop", name], capture_output=True, timeout=60)
        return
    except Exception as e:
        logger.warning(f"docker exec でのアンロードに失敗、HTTPで再試行: {e}")
    _unload_ollama_http(ollama_base_url)


def _unload_ollama_http(ollama_base_url: str):
    """restart前に、Ollamaに現在ロードされているモデルを明示的にアンロードしておく。
    モデル切り替え直後などに旧モデルがVRAMに残ったまま新しいwhisperロードと重なり
    OOMになるのを防ぐ(モデル比較検証時の安全策)。"""
    try:
        with httpx.Client(timeout=10.0) as client:
            resp = client.get(f"{ollama_base_url}/api/ps")
            resp.raise_for_status()
            models = resp.json().get("models", [])
            for m in models:
                name = m["name"]
                logger.info(f"Ollamaモデル {name} を事前アンロード中...")
                client.post(f"{ollama_base_url}/api/generate", json={"model": name, "keep_alive": 0}, timeout=30.0)
    except Exception as e:
        logger.warning(f"Ollama事前アンロードに失敗(続行): {e}")


def restart_app_container(container_name: str = "minutes-app"):
    logger.info(f"docker restart {container_name} を実行中...")
    result = subprocess.run(["docker", "restart", container_name], capture_output=True, timeout=60)
    if result.returncode != 0:
        raise RuntimeError(f"docker restart失敗: {result.stderr.decode(errors='replace')}")
    logger.info("restartコマンド完了。起動待機中...")


def wait_for_ready(base_url: str, timeout_sec: float = 180.0):
    deadline = time.time() + timeout_sec
    with httpx.Client(timeout=5.0) as client:
        while time.time() < deadline:
            try:
                resp = client.get(base_url + "/")
                if resp.status_code == 200:
                    logger.info("アプリ起動確認OK")
                    return
            except httpx.HTTPError:
                pass
            time.sleep(3)
    raise TimeoutError(f"{base_url} が {timeout_sec}秒以内に起動しませんでした")


def wait_for_quiescence(base_url: str, session_id: str, poll_sec: float, stable_rounds: int, timeout_sec: float):
    logger.info("文字起こしの安定化を待機中...")
    deadline = time.time() + timeout_sec
    last_count = -1
    stable_hits = 0
    with httpx.Client(timeout=10.0) as client:
        while time.time() < deadline:
            resp = client.get(f"{base_url}/api/transcript/{session_id}")
            resp.raise_for_status()
            segments = resp.json()["segments"]
            count = len(segments)
            if count == last_count:
                stable_hits += 1
                if stable_hits >= stable_rounds:
                    logger.info(f"安定化確認(セグメント数={count})")
                    return segments
            else:
                stable_hits = 0
            last_count = count
            time.sleep(poll_sec)
    logger.warning("安定化タイムアウト。現時点の文字起こしで続行します。")
    resp = httpx.get(f"{base_url}/api/transcript/{session_id}", timeout=10.0)
    return resp.json()["segments"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--skip-restart", action="store_true", help="デバッグ用: コンテナ再起動をスキップ")
    parser.add_argument("--script", default=None, help="台本yamlのパス(省略時はconfig.yamlのpaths.script)")
    parser.add_argument("--audio-dir", default=None, help="音声(internal_mix.wav/bt_mix.wav)の場所(省略時はconfig.yamlのpaths.audio_dir)")
    parser.add_argument("--monitor-interval", type=float, default=60.0, help="リソース監視のポーリング間隔(秒)")
    parser.add_argument("--speed", type=float, default=1.0,
                        help="注入速度の倍率。2.0なら5秒分の音声を2.5秒ごとに送る(処理能力の余裕の確認用)")
    parser.add_argument("--legacy-bt-timing", action="store_true",
                        help="旧来の注入(BTとinternalが両方とも音声の先頭から送信=BTが開始遅れの分だけ早く届く)を再現する")
    parser.add_argument("--bt-offset", type=float, default=None, help="BT窓を何秒先に開始するか(省略時はconfigの範囲からランダム)")
    parser.add_argument("--no-generate", action="store_true", help="議事録生成を行わない(文字起こしのみの試験)")
    args = parser.parse_args()

    cfg = load_yaml(TESTING_DIR / "config.yaml")
    script = load_yaml(TESTING_DIR / (args.script or cfg["paths"]["script"]))

    run_id = args.run_id or datetime.now().strftime("%Y%m%d_%H%M%S")
    run_dir = TESTING_DIR / cfg["paths"]["results_dir"] / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    audio_dir = TESTING_DIR / (args.audio_dir or cfg["paths"]["audio_dir"])
    internal_wav = audio_dir / "internal_mix.wav"
    bt_wav = audio_dir / "bt_mix.wav"
    if not internal_wav.exists() or not bt_wav.exists():
        raise FileNotFoundError(f"音声ファイルが見つかりません: {internal_wav}, {bt_wav}。先にtts/generate_audio.pyを実行してください。")

    base_url = cfg["system"]["base_http_url"]
    ws_host = cfg["system"]["host_for_ws"]
    ws_scheme = cfg["system"]["ws_scheme"]

    stop_monitor = threading.Event()
    monitor_thread = threading.Thread(
        target=monitor_resources,
        args=(run_dir, [cfg["system"]["compose_service"], "minutes-ollama"], stop_monitor, args.monitor_interval),
        daemon=True,
    )
    monitor_thread.start()
    logger.info(f"リソース監視を開始しました(間隔={args.monitor_interval}秒): {run_dir / 'resource_timeline.csv'}")

    try:
        _run(args, cfg, script, run_id, run_dir, audio_dir, internal_wav, bt_wav, base_url, ws_host, ws_scheme)
    finally:
        stop_monitor.set()
        monitor_thread.join(timeout=args.monitor_interval + 15.0)


def _run(args, cfg, script, run_id, run_dir, audio_dir, internal_wav, bt_wav, base_url, ws_host, ws_scheme):
    restart_epoch = time.time()
    if not args.skip_restart:
        unload_ollama_models_for_safety()
        restart_app_container()
        wait_for_ready(base_url, timeout_sec=180.0)
    else:
        logger.info("--skip-restart のため再起動をスキップ")
        wait_for_ready(base_url, timeout_sec=30.0)

    session_id = gen_session_id()
    logger.info(f"run_id={run_id} session_id={session_id}")

    with httpx.Client(timeout=15.0) as client:
        resp = client.post(f"{base_url}/api/session/reset", params={"session_id": session_id})
        resp.raise_for_status()

        meta = script["meta"]
        resp = client.post(
            f"{base_url}/api/session/meta",
            json={
                "session_id": session_id,
                "trial_name": meta["trial_name"],
                "location": meta["location"],
                "client_attendees": meta["client_attendees"],
                "our_attendees": meta["our_attendees"],
            },
        )
        resp.raise_for_status()

    logger.info("音声をWebM/Opusにエンコードし、Cluster境界で分割中...")
    internal_chunks = prepare_chunks(
        internal_wav, run_dir, "internal",
        sample_rate=cfg["audio"]["sample_rate"], bitrate=cfg["audio"]["opus_bitrate"],
        cluster_time_limit_ms=int(cfg["injection"]["chunk_interval_seconds"] * 1000),
    )
    bt_chunks = prepare_chunks(
        bt_wav, run_dir, "bt",
        sample_rate=cfg["audio"]["sample_rate"], bitrate=cfg["audio"]["opus_bitrate"],
        cluster_time_limit_ms=int(cfg["injection"]["chunk_interval_seconds"] * 1000),
    )

    bt_offset_lo, bt_offset_hi = cfg["injection"]["bt_start_offset_seconds"]
    bt_start_offset = args.bt_offset if args.bt_offset is not None else random.uniform(bt_offset_lo, bt_offset_hi)
    logger.info(f"BT窓を{bt_start_offset:.1f}秒先行して開始します(実運用の操作手順を模擬)")
    if not args.legacy_bt_timing:
        # 実運用では両マイクが同じ瞬間の音を拾うので、先に録音を始めたBT側の音声は、開始遅れの分だけ
        # 前に無音が付いた形になる。旧来はこれを入れておらず、BTの音がinternalより早く届いていた。
        import numpy as np
        import soundfile as sf
        x, sr = sf.read(bt_wav, dtype="float32")
        padded = run_dir / "bt_aligned.wav"
        sf.write(padded, np.concatenate([np.zeros(int(bt_start_offset * sr), dtype="float32"), x]), sr)
        bt_chunks = prepare_chunks(
            padded, run_dir, "bt",
            sample_rate=cfg["audio"]["sample_rate"], bitrate=cfg["audio"]["opus_bitrate"],
            cluster_time_limit_ms=int(cfg["injection"]["chunk_interval_seconds"] * 1000),
        )

    internal_ws_url = f"{ws_scheme}://{ws_host}/ws/audio/internal?session_id={session_id}"
    bt_ws_url = f"{ws_scheme}://{ws_host}/ws/audio/bt?session_id={session_id}"

    t0 = time.time()
    internal_start_wallclock = t0 + bt_start_offset / args.speed
    timing: dict = {}
    asyncio.run(
        run_injection_ws(
            internal_ws_url=internal_ws_url,
            bt_ws_url=bt_ws_url,
            internal_chunks=internal_chunks,
            bt_chunks=bt_chunks,
            interval=cfg["injection"]["chunk_interval_seconds"] / args.speed,
            jitter=cfg["injection"]["chunk_jitter_seconds"] / args.speed,
            bt_start_offset=bt_start_offset / args.speed,
            timing=timing,
        )
    )
    lat = [timing["received"][k] - timing["sent"][k] for k in sorted(timing.get("received", {})) if k in timing["sent"]]
    with open(run_dir / "latency.json", "w", encoding="utf-8") as f:
        json.dump({"sent": timing.get("sent", {}), "received": timing.get("received", {}), "speed": args.speed}, f)
    if lat:
        import statistics
        logger.info(f"文字起こし遅延(送信→表示): 中央値 {statistics.median(lat):.1f}s 最大 {max(lat):.1f}s 件数 {len(lat)}")
    injection_duration = time.time() - t0
    logger.info(f"音声注入完了 ({injection_duration:.1f}秒)")

    segments = wait_for_quiescence(
        base_url, session_id,
        poll_sec=cfg["injection"]["quiescence_poll_seconds"],
        stable_rounds=cfg["injection"]["quiescence_stable_rounds"],
        timeout_sec=cfg["injection"]["quiescence_timeout_seconds"],
    )

    with open(run_dir / "transcript.json", "w", encoding="utf-8") as f:
        json.dump({"session_id": session_id, "segments": segments}, f, ensure_ascii=False, indent=2)
    logger.info(f"文字起こし segments={len(segments)} を保存しました")

    generate_duration, filename = None, None
    if args.no_generate:
        logger.info("--no-generate のため議事録生成を省略")
    else:
        generate_duration, filename = _generate(base_url, session_id, run_dir)

    run_info = {
        "run_id": run_id,
        "session_id": session_id,
        "timestamp": datetime.now().isoformat(),
        "injection_duration_sec": round(injection_duration, 1),
        "generate_duration_sec": round(generate_duration, 1) if generate_duration else None,
        "bt_start_offset_sec": round(bt_start_offset, 2),
        "bt_timing": "legacy" if args.legacy_bt_timing else "aligned",
        "speed": args.speed,
        "internal_start_wallclock": internal_start_wallclock,
        "restart_epoch": restart_epoch,
        "num_segments": len(segments),
        "filename": filename,
    }
    with open(run_dir / "run_info.json", "w", encoding="utf-8") as f:
        json.dump(run_info, f, ensure_ascii=False, indent=2)

    print(f"\n=== 完了: {run_dir} ===")
    print(json.dumps(run_info, ensure_ascii=False, indent=2))


def _generate(base_url: str, session_id: str, run_dir: Path):
    logger.info("議事録生成を要求中(/api/generate)...")
    t1 = time.time()
    with httpx.Client(timeout=GENERATE_TIMEOUT_SECONDS) as client:
        resp = client.post(f"{base_url}/api/generate", json={"session_id": session_id})
        resp.raise_for_status()
        gen_result = resp.json()
        generate_duration = time.time() - t1
        logger.info(f"議事録生成完了 ({generate_duration:.1f}秒): {gen_result}")

        filename = gen_result["filename"]
        resp = client.get(f"{base_url}/api/download/{filename}")
        resp.raise_for_status()
        minutes_path = run_dir / f"minutes{Path(filename).suffix}"
        minutes_path.write_bytes(resp.content)
        logger.info(f"議事録を保存しました: {minutes_path}")
    return generate_duration, filename


if __name__ == "__main__":
    main()
