import subprocess, os, sys, signal, time
from datetime import datetime

# Performance tuning via environment variables
OUTPUT_FPS = os.getenv("OUTPUT_FPS", "25")
BANNER_OVERLAY_FPS = os.getenv("BANNER_OVERLAY_FPS", "5")

def log(msg):
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}")

def lire_clef():
    try:
        return open("key.txt", encoding="utf-8").read().strip()
    except FileNotFoundError:
        log("❌ key.txt introuvable (will still try to stream)")
        return None

def chercher_un_mp3(dossier="musique"):
    for r, _, fs in os.walk(dossier):
        for f in fs:
            if f.lower().endswith(".mp3"):
                return os.path.join(r, f)
    return None

def build_ffmpeg_cmd(video_path, mp3_path, rtmp_url, size_raw, fps_raw):
    # Stream main video in real-time without looping; loop audio so it never ends first
    inputs = [
        "-re", "-i", video_path,
        "-stream_loop", "-1", "-i", mp3_path,
        # Increase queue for the raw banner input to reduce stalls
        "-thread_queue_size", "1024",
        "-f", "rawvideo", "-pixel_format", "bgr24",
        "-video_size", size_raw, "-framerate", fps_raw, "-i", "-",
    ]

    # CPU-friendly path: keep everything in yuv420p, throttle banner branch, and hard-cap 25 fps
    filters = (
        f"[0:v]scale=1280:720:flags=fast_bilinear,format=yuv420p[v0];"
        f"[2:v]fps={BANNER_OVERLAY_FPS},format=yuv420p[banner];"
        f"[v0][banner]overlay=0:H-h,fps={OUTPUT_FPS}[out]"
    )

    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "info",
        *inputs,
        "-filter_complex", filters,
        "-map", "[out]", "-map", "1:a",
        "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency", "-pix_fmt", "yuv420p",
        "-b:v", "2500k", "-maxrate", "2500k", "-bufsize", "5000k",
        "-x264-params", "scenecut=0:rc-lookahead=0:ref=1:bframes=0:keyint=50:min-keyint=50",
        "-s", "1280x720", "-c:a", "aac", "-ar", "44100", "-b:a", "128k",
        "-threads", "0",
        "-shortest",  # end when main video ends; loop advances to next video
        "-r", OUTPUT_FPS,
        "-f", "flv", rtmp_url,
    ]
    return cmd

def build_preview_cmd(video_path, mp3_path, size_raw, fps_raw):
    inputs = [
        "-re", "-i", video_path,
        "-stream_loop", "-1", "-i", mp3_path,
        "-thread_queue_size", "1024",
        "-f", "rawvideo", "-pixel_format", "bgr24",
        "-video_size", size_raw, "-framerate", fps_raw, "-i", "-",
    ]

    # Match the streaming path: yuv420p + banner throttled to reduce CPU, force 25 fps
    filters = (
        f"[0:v]scale=1280:720:flags=fast_bilinear,format=yuv420p[v0];"
        f"[2:v]fps={BANNER_OVERLAY_FPS},format=yuv420p[b];"
        f"[v0][b]overlay=0:H-h,fps={OUTPUT_FPS}[out]"
    )

    cmd = [
        "ffplay", "-hide_banner", "-loglevel", "info",
        *inputs,
        "-filter_complex", filters,
        "-map", "[out]", "-map", "1:a",
        "-sync", "ext",
        "-fflags", "+genpts",
    ]
    return cmd

def build_local_file_cmd(video_paths, mp3_path, output_path, size_raw, fps_raw, duration_sec=90):
    # Build inputs: multiple videos (no loop) + looped audio + raw banner
    inputs = []
    for vp in video_paths:
        inputs += ["-i", vp]
    inputs += ["-stream_loop", "-1", "-i", mp3_path]
    inputs += [
        "-thread_queue_size", "1024",
        "-f", "rawvideo", "-pixel_format", "bgr24", "-video_size", size_raw, "-framerate", fps_raw, "-i", "-",
    ]

    # Build filtergraph: scale each video, concat them, then overlay banner, force fps=25
    num_v = len(video_paths)
    scale_parts = []
    for i in range(num_v):
        scale_parts.append(f"[{i}:v]scale=1280:720:flags=fast_bilinear[v{i}]")
    concat_inputs = "".join([f"[v{i}]" for i in range(num_v)])
    concat_part = f"{concat_inputs}concat=n={num_v}:v=1:a=0[vc]"
    raw_index = num_v + 1  # after videos and audio input
    # Keep yuv420p throughout, throttle banner to 5 fps, then hard-cap final to 25 fps
    overlay_part = (
        f"[vc]format=yuv420p[vc420];[{raw_index}:v]fps={BANNER_OVERLAY_FPS},format=yuv420p[b420];"
        f"[vc420][b420]overlay=0:H-h,fps={OUTPUT_FPS}[out]"
    )
    filters = ";".join(scale_parts + [concat_part, overlay_part])

    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "info",
        *inputs,
        "-filter_complex", filters,
        "-map", "[out]", "-map", f"{num_v}:a",  # audio is after videos
        "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency", "-pix_fmt", "yuv420p",
        "-b:v", "2500k", "-maxrate", "2500k", "-bufsize", "5000k",
        "-x264-params", "scenecut=0:rc-lookahead=0:ref=1:bframes=0:keyint=50:min-keyint=50",
        "-s", "1280x720", "-c:a", "aac", "-ar", "44100", "-b:a", "128k",
        "-threads", "0",
        "-r", "25",
        "-t", str(duration_sec),
        "-f", "mp4", "-movflags", "+faststart", output_path,
    ]
    return cmd

def lancer_stream():
    # Resolve YouTube RTMP URL / modes
    key = lire_clef()
    use_preview = False
    use_local_file = False
    if not key or key == "YOUR_YOUTUBE_STREAMING_KEY_HERE":
        # Default to local file recording for 90 seconds
        use_local_file = True
        log("💾 No YouTube key found — recording local file for 90 seconds.")
        rtmp = None
    else:
        # Prefer RTMPS (TLS) for YouTube ingestion to avoid network/firewall issues
        rtmp = f"rtmps://a.rtmps.youtube.com/live2/{key}"

    # Locate inputs
    mp3 = chercher_un_mp3() or "musique/From Here on In - Everet Almond.mp3"
    if not os.path.exists(mp3):
        log("❌ Aucun MP3 trouvé. Please add an MP3 under 'musique/'.")
        return

    # Playlist and file-change detection (original behavior)
    videos = [
        "../map_day_night/terminator_line/terminator.mp4",
        "../automat/meteo.mp4",
    ]
    videos = [v for v in videos if os.path.exists(v)]
    if not videos:
        log("❌ Aucune vidéo trouvée. Please ensure input videos exist.")
        return
    stamps = {v: (os.stat(v).st_mtime if os.path.exists(v) else None) for v in videos}
    current_index = 0
    retry_delay = 5

    def stop_all(sig, frame):
        log("⛔ Arrêt détecté, fermeture…")
        try:
            if banner_proc and banner_proc.poll() is None:
                banner_proc.terminate()
        except Exception:
            pass
        try:
            if ffmpeg_proc and ffmpeg_proc.poll() is None:
                ffmpeg_proc.terminate()
        except Exception:
            pass
        os._exit(0)

    signal.signal(signal.SIGINT, stop_all)
    signal.signal(signal.SIGTERM, stop_all)

    # For local file mode: single 90s recording, no loop
    if use_local_file:
        log("🚀 Starting banner_raw.py…")
        banner_proc = subprocess.Popen([sys.executable, "banner_raw.py"], stdout=subprocess.PIPE, bufsize=10**8)
        header = banner_proc.stdout.readline().decode("ascii", errors="ignore").strip()
        if "|" not in header:
            log(f"❌ Header invalide : '{header}'")
            try:
                banner_proc.terminate(); banner_proc.wait()
            except Exception:
                pass
            return
        size_raw, fps_raw = header.split("|", 1)
        output_path = os.path.abspath("test_output.mp4")
        try:
            if os.path.exists(output_path):
                os.remove(output_path)
        except Exception:
            pass
        log(f"▶️ Recording local file: {output_path} (90 seconds)")
        cmd = build_local_file_cmd(videos, mp3, output_path, size_raw, fps_raw, duration_sec=30)
        ffmpeg_proc = subprocess.Popen(cmd, stdin=banner_proc.stdout, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
        banner_proc.stdout.close()

        # Install a local signal handler to gracefully finalize MP4 on Ctrl+C
        import signal as _signal
        def _local_finalize(sig, frame):
            log("⏳ Interrupt received — finalizing MP4 (sending SIGINT to ffmpeg)…")
            try:
                ffmpeg_proc.send_signal(_signal.SIGINT)
            except Exception:
                pass
            try:
                banner_proc.terminate()
            except Exception:
                pass
        _old_int = _signal.getsignal(_signal.SIGINT)
        _old_term = _signal.getsignal(_signal.SIGTERM)
        _signal.signal(_signal.SIGINT, _local_finalize)
        _signal.signal(_signal.SIGTERM, _local_finalize)

        last_lines = []
        for line in ffmpeg_proc.stdout:
            if not line:
                break
            sys.stdout.write(line); sys.stdout.flush()
            last_lines.append(line.rstrip())
            if len(last_lines) > 50:
                last_lines.pop(0)
        rc = None
        try:
            rc = ffmpeg_proc.wait(timeout=10)
        except Exception:
            rc = None
        try:
            banner_proc.terminate(); banner_proc.wait(timeout=5)
        except Exception:
            pass
        # Restore previous handlers
        try:
            _signal.signal(_signal.SIGINT, _old_int)
            _signal.signal(_signal.SIGTERM, _old_term)
        except Exception:
            pass
        if rc == 0 and os.path.exists(output_path):
            log(f"✅ Local file created: {output_path}")
        else:
            log("❌ FFmpeg did not produce the output file. Last log lines:")
            for l in last_lines[-10:]:
                print(l)
        return

    # Streaming/Preview: playlist loop with file-change detection
    while True:
        video = videos[current_index]
        last_stamp = stamps.get(video)

        log("🚀 Démarrage banner_raw.py…")
        banner_proc = subprocess.Popen([sys.executable, "banner_raw.py"], stdout=subprocess.PIPE, bufsize=10**8)
        header = banner_proc.stdout.readline().decode("ascii", errors="ignore").strip()
        if "|" not in header:
            log(f"❌ Header invalide : '{header}'")
            try:
                banner_proc.terminate(); banner_proc.wait()
            except Exception:
                pass
            time.sleep(retry_delay)
            continue
        size_raw, fps_raw = header.split("|", 1)
        log(f"Taille bannière : {size_raw}, FPS bannière : {fps_raw}")

        if use_preview:
            log(f"▶️ Local preview: {os.path.basename(video)} + banner")
            cmd = build_preview_cmd(video, mp3, size_raw, fps_raw)
        else:
            log(f"▶️ Streaming {os.path.basename(video)} to YouTube RTMP…")
            cmd = build_ffmpeg_cmd(video, mp3, rtmp, size_raw, fps_raw)

        ffmpeg_proc = subprocess.Popen(cmd, stdin=banner_proc.stdout, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
        banner_proc.stdout.close()

        while True:
            line = ffmpeg_proc.stdout.readline()
            if not line:
                break
            sys.stdout.write(line); sys.stdout.flush()

            # Detect file modifications to rotate
            try:
                current_stamp = os.stat(video).st_mtime
            except Exception:
                current_stamp = None
            if current_stamp != last_stamp:
                log(f"🔄 {os.path.basename(video)} modifié → passage au suivant")
                stamps[video] = current_stamp
                try:
                    ffmpeg_proc.terminate(); ffmpeg_proc.wait()
                except Exception:
                    pass
                break

        # Cleanup session
        try:
            if ffmpeg_proc.poll() is None:
                ffmpeg_proc.terminate(); ffmpeg_proc.wait()
        except Exception:
            pass
        try:
            banner_proc.terminate(); banner_proc.wait()
        except Exception:
            pass

        # Rotate playlist for streaming; for preview, exit after first run
        if use_preview:
            break
        current_index = (current_index + 1) % len(videos)
        log(f"⏱ Nouvelle tentative dans {retry_delay}s…")
        time.sleep(retry_delay)

if __name__ == "__main__":
    lancer_stream()
