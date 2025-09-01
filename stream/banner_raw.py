import sys
import os
import json
import asyncio
import aiohttp
import logging
import numpy as np
import cv2
import time
import threading
import queue
from datetime import datetime
from pytz import timezone

# Platform-specific setup
if sys.platform.startswith("win"):
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

# ==== CONFIGURATION ====
HAUTEUR_BANDEAU = 50                       # pixels
WIDTH           = 1280                     # pixels
COULEUR_BANDEAU = (255, 0, 0)              # BGR bleu pur
COULEUR_BANDEAU_ARRAY = np.array([255, 0, 0], dtype=np.uint8)  # For numpy operations
ECHELLE_TEXTE   = 0.6
EPAISSEUR_TEXTE = 2
ECHELLE_ICONES  = 0.5
FPS             = int(os.getenv("BANNER_FPS", "10"))  # Lower FPS for pipe to reduce CPU/IO
FRAME_DELAY     = 1 / FPS
LEFT_SWITCH_SEC = 10
FADE_IN_SEC     = 0.5
FADE_OUT_SEC    = 0.5
PIXELS_PER_SEC  = 50   # vitesse de défilement en pixels/sec
# Paged display settings: show N flags for T seconds, then brief hide, then next N
FLAGS_PER_PAGE   = int(os.getenv("FLAGS_PER_PAGE", "4"))
PAGE_DURATION_SEC= float(os.getenv("PAGE_DURATION_SEC", "12"))
PAGE_GAP_SEC     = float(os.getenv("PAGE_GAP_SEC", "0.5"))
PAGED_MODE       = os.getenv("BANNER_PAGED", "1") != "0"

# Performance settings - Aggressively optimized for CPU performance
BUFFER_SIZE = 200  # Much larger buffer for smoother performance
WORKER_THREADS = 16  # More worker threads for better CPU utilization
FRAME_POOL_SIZE = 50  # Much larger frame pool to reduce memory allocation
ENABLE_TEXT_CACHE = True  # Enable aggressive text caching
ENABLE_IMAGE_CACHE = True  # Enable aggressive image caching

# Configurable logging (default WARNING to reduce overhead)
log_level_name = os.getenv("BANNER_LOG_LEVEL", "WARNING").upper()
log_level = getattr(logging, log_level_name, logging.WARNING)
logging.basicConfig(level=log_level, format="%(asctime)s [%(levelname)s] %(message)s")

# Load configuration
try:
    cfg = json.load(open("capital_time.json", encoding="utf8"))
    cities = cfg["cities"]
    airports = json.load(open("airports.json", encoding="utf8"))["airports"]
except Exception as e:
    logging.error(f"Failed to load config: {e}")
    cities = []
    airports = []

# Weather API setup (optional)
try:
    API_KEY = open("../script/api/accuweatherapi.txt", encoding="utf8").read().strip()
    if API_KEY == "YOUR_ACCUWEATHER_API_KEY_HERE":
        API_KEY = None
    DEFAULT_PARAMS = {"appid": API_KEY, "units": "metric"} if API_KEY else {}
except FileNotFoundError:
    API_KEY = None
    DEFAULT_PARAMS = {}

# Fallback weather data
FALLBACK_WEATHER = {
    "Paris": (18, "01d"), "London": (15, "02d"), "New York": (22, "01d"),
    "Tokyo": (25, "01d"), "Sydney": (20, "01d"), "Dubai": (35, "01d"),
    "Moscow": (8, "13d"), "Beijing": (23, "01d"), "Mumbai": (30, "01d"),
    "Cairo": (28, "01d")
}

# Global state
flags_cache = {}
icons_cache = {}
right_entries = []
text_sizes_cache = {}
stop_flag = False
strip_dirty_global = False

# Frame buffer system
frame_buffer = queue.Queue(maxsize=BUFFER_SIZE)
output_buffer = queue.Queue(maxsize=BUFFER_SIZE)
BATCH_SIZE = int(os.getenv("BANNER_OUTPUT_BATCH", "2"))  # batch 2 frames per write by default

class FrameProcessor:
    """Handles frame processing in separate threads"""
    
    def __init__(self):
        self.frame_pool = []
        self.current_index = 0
        self.lock = threading.Lock()
        
        # Pre-allocate frames - Optimized for CPU performance
        for _ in range(FRAME_POOL_SIZE):  # Use configurable frame pool size
            frame = np.full((HAUTEUR_BANDEAU, WIDTH, 3), COULEUR_BANDEAU, np.uint8)
            self.frame_pool.append(frame)
    
    def get_frame(self):
        """Get a frame from the pool"""
        with self.lock:
            frame = self.frame_pool[self.current_index]
            self.current_index = (self.current_index + 1) % len(self.frame_pool)
            frame[:] = COULEUR_BANDEAU_ARRAY
            return frame
    
    def blend_rgba_optimized(self, dest, src, x, y):
        """Optimized alpha blending"""
        if src is None:
            return
            
        h, w = src.shape[:2]
        if x < 0 or y < 0 or x + w > dest.shape[1] or y + h > dest.shape[0]:
            return
            
        # If source has alpha channel, blend; otherwise copy directly
        if src.shape[2] == 4:
            alpha = src[:, :, 3:4].astype(np.float32) / 255.0
            roi = dest[y:y+h, x:x+w]
            dest[y:y+h, x:x+w] = (
                (src[:, :, :3].astype(np.float32) * alpha +
                 roi.astype(np.float32) * (1 - alpha))
            ).astype(np.uint8)
        else:
            # 3-channel image: direct overwrite into ROI
            dest[y:y+h, x:x+w] = src[:, :, :3]

class BannerRenderer:
    """Handles banner rendering and optimization"""
    
    def __init__(self):
        self.processor = FrameProcessor()
        self.scroll_offset = 0.0
        self.frame_count = 0
        self.left_w = WIDTH // 4
        
        # Pre-calculate text sizes
        self.precalculate_text_sizes()
        
        # SMART: Pre-calculate time strings for all timezones (updated every minute)
        self.time_cache = {}
        self.last_time_update = 0
        self.update_time_cache()
        
        # SMART: Pre-calculate total width once
        self.cached_total_width = 0
        self.last_width_update = 0
        
        # Pre-rendered assets (built once and reused)
        self.left_overlays = {}
        self.ALPHA_STEPS = 16
        self.left_preblends = {}
        self._build_left_overlays()
        self._build_left_preblends()
        self.scroll_strip = None
        self.strip_total_width = 0
        self.strip_dirty = True
        self.last_strip_build = 0

        # Paged mode assets
        self.paged_pages = []  # list of np arrays of shape (H, zone_w, 3)
        self.pages_dirty = True
        self.paged_zone_w = 0
        self.start_time = time.time()

    def _build_left_overlays(self):
        """Pre-render the left text overlays to avoid per-frame putText."""
        texts = ["Banana Weather", "Airport Weather"]
        for txt in texts:
            overlay = np.full((HAUTEUR_BANDEAU, self.left_w, 3), COULEUR_BANDEAU, np.uint8)
            cv2.putText(
                overlay,
                txt,
                (10, HAUTEUR_BANDEAU // 2 + 5),
                cv2.FONT_HERSHEY_SIMPLEX,
                ECHELLE_TEXTE,
                (255, 255, 255),
                EPAISSEUR_TEXTE,
                lineType=cv2.LINE_8,
            )
            self.left_overlays[txt] = overlay

    def _build_left_preblends(self):
        """Precompute blended left overlays for discrete alpha steps."""
        base = np.full((HAUTEUR_BANDEAU, self.left_w, 3), COULEUR_BANDEAU, np.uint8)
        for txt, overlay in self.left_overlays.items():
            blends = []
            for i in range(self.ALPHA_STEPS + 1):
                a = i / self.ALPHA_STEPS
                blended = cv2.addWeighted(overlay, a, base, 1 - a, 0)
                blends.append(blended)
            self.left_preblends[txt] = blends

    def _build_scroll_strip(self, zone_w: int):
        """Pre-render the scrolling strip once; then slice per frame."""
        # Compute total content width using cached text sizes and images
        total = 0
        for name, tz, tmp, ic, cc in right_entries:
            fl = flags_cache.get(cc)
            if fl is not None:
                total += fl.shape[1] + 10
            total += text_sizes_cache.get(name, 100) + 10
            time_text = self.time_cache.get(tz, "--:--")
            total += text_sizes_cache.get(time_text, 50) + 10
            wi = icons_cache.get(ic)
            if wi is not None:
                total += wi.shape[1] + 10
            total += text_sizes_cache.get(str(tmp), 50) + 30

        total = max(total, 1)

        base = np.full((HAUTEUR_BANDEAU, total, 3), COULEUR_BANDEAU, np.uint8)
        x = 0
        y = HAUTEUR_BANDEAU // 2 + 5
        for name, tz, tmp, ic, cc in right_entries:
            # Flag
            fl = flags_cache.get(cc)
            if fl is not None:
                self.processor.blend_rgba_optimized(base, fl, x, (HAUTEUR_BANDEAU - fl.shape[0]) // 2)
                x += fl.shape[1] + 10

            # City name
            cv2.putText(base, name, (x, y), cv2.FONT_HERSHEY_SIMPLEX, ECHELLE_TEXTE, (255, 255, 255), EPAISSEUR_TEXTE, lineType=cv2.LINE_8)
            x += text_sizes_cache.get(name, 100) + 10

            # Time (cached)
            ttext = self.time_cache.get(tz, "--:--")
            cv2.putText(base, ttext, (x, y), cv2.FONT_HERSHEY_SIMPLEX, ECHELLE_TEXTE, (255, 255, 255), EPAISSEUR_TEXTE, lineType=cv2.LINE_8)
            x += text_sizes_cache.get(ttext, 50) + 10

            # Weather icon
            wi = icons_cache.get(ic)
            if wi is not None:
                self.processor.blend_rgba_optimized(base, wi, x, (HAUTEUR_BANDEAU - wi.shape[0]) // 2)
                x += wi.shape[1] + 10

            # Temperature
            ts = str(tmp)
            cv2.putText(base, ts, (x, y), cv2.FONT_HERSHEY_SIMPLEX, ECHELLE_TEXTE, (255, 255, 255), EPAISSEUR_TEXTE, lineType=cv2.LINE_8)
            x += text_sizes_cache.get(ts, 50) + 20

        # Tile the strip enough times to always cover ROI slices safely
        # We ensure concatenated width >= total + zone_w for any start < total
        repeats = 2 if total == 0 else max(2, (zone_w + total + total - 1) // total)
        self.scroll_strip = np.ascontiguousarray(np.concatenate([base] * repeats, axis=1))
        self.strip_total_width = total
        self.strip_dirty = False
        self.last_strip_build = time.time()

    def _build_paged_pages(self, zone_w: int):
        """Build static pages with FLAGS_PER_PAGE entries per page."""
        pages = []
        if not right_entries:
            # Empty page
            pages.append(np.full((HAUTEUR_BANDEAU, zone_w, 3), COULEUR_BANDEAU, np.uint8))
        else:
            # Chunk entries
            for i in range(0, len(right_entries), max(1, FLAGS_PER_PAGE)):
                chunk = right_entries[i:i+max(1, FLAGS_PER_PAGE)]
                # Compute required width
                total = 0
                for name, tz, tmp, ic, cc in chunk:
                    fl = flags_cache.get(cc)
                    if fl is not None:
                        total += fl.shape[1] + 10
                    total += text_sizes_cache.get(name, 100) + 10
                    ttext = self.time_cache.get(tz, "--:--")
                    total += text_sizes_cache.get(ttext, 50) + 10
                    wi = icons_cache.get(ic)
                    if wi is not None:
                        total += wi.shape[1] + 10
                    total += text_sizes_cache.get(str(tmp), 50) + 30

                total = max(total, 1)
                # Build content strip
                base = np.full((HAUTEUR_BANDEAU, total, 3), COULEUR_BANDEAU, np.uint8)
                x = 0
                y = HAUTEUR_BANDEAU // 2 + 5
                for name, tz, tmp, ic, cc in chunk:
                    fl = flags_cache.get(cc)
                    if fl is not None:
                        self.processor.blend_rgba_optimized(base, fl, x, (HAUTEUR_BANDEAU - fl.shape[0]) // 2)
                        x += fl.shape[1] + 10
                    cv2.putText(base, name, (x, y), cv2.FONT_HERSHEY_SIMPLEX, ECHELLE_TEXTE, (255, 255, 255), EPAISSEUR_TEXTE, lineType=cv2.LINE_8)
                    x += text_sizes_cache.get(name, 100) + 10
                    ttext = self.time_cache.get(tz, "--:--")
                    cv2.putText(base, ttext, (x, y), cv2.FONT_HERSHEY_SIMPLEX, ECHELLE_TEXTE, (255, 255, 255), EPAISSEUR_TEXTE, lineType=cv2.LINE_8)
                    x += text_sizes_cache.get(ttext, 50) + 10
                    wi = icons_cache.get(ic)
                    if wi is not None:
                        self.processor.blend_rgba_optimized(base, wi, x, (HAUTEUR_BANDEAU - wi.shape[0]) // 2)
                        x += wi.shape[1] + 10
                    ts = str(tmp)
                    cv2.putText(base, ts, (x, y), cv2.FONT_HERSHEY_SIMPLEX, ECHELLE_TEXTE, (255, 255, 255), EPAISSEUR_TEXTE, lineType=cv2.LINE_8)
                    x += text_sizes_cache.get(ts, 50) + 20

                # Create page of exact zone width and center content if narrower
                page = np.full((HAUTEUR_BANDEAU, zone_w, 3), COULEUR_BANDEAU, np.uint8)
                if total <= zone_w:
                    x0 = (zone_w - total) // 2
                    page[:, x0:x0+total] = base
                else:
                    page[:, :] = base[:, :zone_w]
                pages.append(np.ascontiguousarray(page))

        self.paged_pages = pages
        self.pages_dirty = False
        self.paged_zone_w = zone_w
    
    def update_time_cache(self):
        """SMART: Update time cache for all timezones once per minute"""
        global cities, airports
        for ent in cities + airports:
            tz = ent["timezone"]
            try:
                now = datetime.now(timezone(tz))
                self.time_cache[tz] = now.strftime("%H:%M")
            except:
                self.time_cache[tz] = "--:--"
        
    def precalculate_text_sizes(self):
        """Pre-calculate all text sizes for performance"""
        global text_sizes_cache
        
        # City names
        for ent in cities + airports:
            name = ent["name"]
            if name not in text_sizes_cache:
                text_sizes_cache[name] = cv2.getTextSize(
                    name, cv2.FONT_HERSHEY_SIMPLEX, ECHELLE_TEXTE, EPAISSEUR_TEXTE
                )[0][0]
        
        # Time formats
        # Time formats (aggressively optimized for CPU performance)
        for hour in range(24):
            for minute in range(0, 60, 15):  # Every 15 minutes for better coverage
                time_str = f"{hour:02d}:{minute:02d}"
                if time_str not in text_sizes_cache:
                    text_sizes_cache[time_str] = cv2.getTextSize(
                        time_str, cv2.FONT_HERSHEY_SIMPLEX, ECHELLE_TEXTE, EPAISSEUR_TEXTE
                    )[0][0]
        
        # Temperature ranges (aggressively optimized for CPU performance)
        for temp in range(-20, 41):  # Extended range for better coverage
            temp_str = str(temp)
            if temp_str not in text_sizes_cache:
                text_sizes_cache[temp_str] = cv2.getTextSize(
                    temp_str, cv2.FONT_HERSHEY_SIMPLEX, ECHELLE_TEXTE, EPAISSEUR_TEXTE
                )[0][0]
    
    def render_frame(self):
        """Render a single banner frame - Optimized for CPU performance"""
        frame = self.processor.get_frame()
        
        # Left side text with fade effect
        self.render_left_text(frame)
        
        # Separation line (fast draw via numpy)
        mid_x = WIDTH // 4
        frame[5:HAUTEUR_BANDEAU-5, mid_x:mid_x+2] = 255
        
        # Right side scrolling content
        self.render_scrolling_content(frame, mid_x)
        
        return frame
    
    def render_left_text(self, frame):
        """Render left side text with fade effects (left ROI only)."""
        phase = self.frame_count % int(LEFT_SWITCH_SEC * FPS)
        fade_in = int(FADE_IN_SEC * FPS)
        fade_out = int(FADE_OUT_SEC * FPS)
        total_frames = int(LEFT_SWITCH_SEC * FPS)
        
        if phase < fade_in:
            alpha = phase / fade_in
        elif phase < total_frames - fade_out:
            alpha = 1.0
        else:
            alpha = 1.0 - ((phase - (total_frames - fade_out)) / fade_out)
        
        alpha = np.clip(alpha, 0.0, 1.0)
        texts = ["Banana Weather", "Airport Weather"]
        current_text = texts[(self.frame_count // total_frames) % len(texts)]
        left_roi = frame[:, :self.left_w]
        # Use precomputed discrete alpha to avoid per-frame blending
        idx = int(round(alpha * self.ALPHA_STEPS))
        np.copyto(left_roi, self.left_preblends[current_text][idx])
    
    def render_scrolling_content(self, frame, mid_x):
        """Render scrolling or paged weather info."""
        zone_w = WIDTH - mid_x - 20

        # Update caches periodically
        current_time = time.time()
        if current_time - self.last_time_update >= 60:
            self.update_time_cache()
            self.last_time_update = current_time
            self.strip_dirty = True

        # If global data changed, rebuild immediately
        global strip_dirty_global
        if strip_dirty_global:
            self.strip_dirty = True
            strip_dirty_global = False

        roi = frame[:, mid_x+10:WIDTH-10]

        if PAGED_MODE:
            # Propagate data/time changes to paged pages
            if self.strip_dirty:
                self.pages_dirty = True
                self.strip_dirty = False
            # Rebuild pages if needed
            if self.pages_dirty or self.paged_zone_w != zone_w:
                self._build_paged_pages(zone_w)

            # Determine current page and gap phase
            elapsed = time.time() - self.start_time
            period = PAGE_DURATION_SEC + PAGE_GAP_SEC
            if period <= 0:
                period = 1.0
            phase = elapsed % period
            if phase < PAGE_DURATION_SEC and self.paged_pages:
                idx = int((elapsed // period) % max(1, len(self.paged_pages)))
                np.copyto(roi, self.paged_pages[idx])
            else:
                # Gap: show clean background
                roi[:] = COULEUR_BANDEAU
        else:
            # Rebuild strip if needed (e.g., time changed)
            if self.scroll_strip is None or self.strip_dirty:
                self._build_scroll_strip(zone_w)
            # Advance scroll and copy slice (integer step)
            self.scroll_offset = (self.scroll_offset + int(PIXELS_PER_SEC * FRAME_DELAY)) % max(self.strip_total_width, 1)
            start = int(self.scroll_offset)
            roi[:] = self.scroll_strip[:, start:start + zone_w]
    
    def get_total_width(self):
        """Calculate total width of scrolling content"""
        total = 0
        for name, tim, tmp, ic, cc in right_entries:
            fl = flags_cache.get(cc)
            if fl is not None:
                total += fl.shape[1] + 10
            total += text_sizes_cache.get(name, 100) + 10
            total += text_sizes_cache.get(tim, 50) + 10
            wi = icons_cache.get(ic)
            if wi is not None:
                total += wi.shape[1] + 10
            total += text_sizes_cache.get(str(tmp), 50) + 30
        return total

def load_caches():
    """Load and cache images"""
    max_h = int(HAUTEUR_BANDEAU * ECHELLE_ICONES)
    
    # Load flags
    for ent in cities + airports:
        cc = ent.get("country_code", "").lower()
        if cc and cc not in flags_cache:
            path = f"../images/flags/{cc}.png"
            try:
                img = cv2.imread(path, cv2.IMREAD_UNCHANGED)
                if img is not None:
                    h0, w0 = img.shape[:2]
                    sc = max_h / h0
                    flags_cache[cc] = cv2.resize(img, (int(w0*sc), int(h0*sc)), cv2.INTER_AREA)
            except Exception as e:
                logging.warning(f"Failed to load flag {cc}: {e}")
    
    # Load weather icons
    for folder in ("../images/icones", "../images/icones/strim_icons"):
        if not os.path.isdir(folder):
            continue
        for fn in os.listdir(folder):
            if not fn.endswith(".png"):
                continue
            key = fn.rsplit(".", 1)[0]
            try:
                img = cv2.imread(f"{folder}/{fn}", cv2.IMREAD_UNCHANGED)
                if img is None:
                    continue
                h0, w0 = img.shape[:2]
                sc = max_h / h0
                icons_cache[key] = cv2.resize(img, (int(w0*sc), int(h0*sc)), cv2.INTER_AREA)
            except Exception as e:
                logging.warning(f"Failed to load icon {key}: {e}")

def fetch_time(tz):
    """Get current time for timezone"""
    try:
        now = datetime.now(timezone(tz))
        return now.strftime("%H:%M")
    except:
        return "--:--"

async def fetch_weather(session, query):
    """Fetch weather data from API or use fallback"""
    if not API_KEY:
        fallback = FALLBACK_WEATHER.get(query)
        return fallback if fallback else (20, "01d")
    
    url = "http://api.openweathermap.org/data/2.5/weather"
    params = {**DEFAULT_PARAMS, "q": query}
    try:
        async with session.get(url, params=params, timeout=5) as resp:
            d = await resp.json()
            return round(d["main"]["temp"]), d["weather"][0]["icon"]
    except Exception as e:
        logging.warning(f"Weather API error for {query}: {e}")
        fallback = FALLBACK_WEATHER.get(query)
        return fallback if fallback else (20, "01d")

async def update_data():
    """Update weather and time data"""
    global right_entries, strip_dirty_global
    try:
        async with aiohttp.ClientSession() as sess:
            tasks = [fetch_weather(sess, e["name"]) for e in (cities + airports)]
            results = await asyncio.gather(*tasks, return_exceptions=True)
        
        entries = []
        for idx, ent in enumerate(cities + airports):
            name = ent["name"]
            tz = ent["timezone"]
            cc = ent.get("country_code", "").lower()
            
            result = results[idx]
            if isinstance(result, Exception):
                tmp, icon = 20, "01d"
            else:
                tmp, icon = result
                if tmp is None:
                    tmp = 20
                if icon is None:
                    icon = "01d"
            
            # SMART: Store timezone instead of calling fetch_time every frame
            entries.append((name, tz, tmp, icon, cc))
        
        right_entries = entries
        # Mark scroll strip dirty so it rebuilds immediately on next frame
        strip_dirty_global = True
    except Exception as e:
        logging.error(f"Failed to update data: {e}")

async def periodic_updates():
    """Periodic data updates"""
    load_caches()
    # Load initial data and mark strip to rebuild immediately
    await update_data()
    while not stop_flag:
        # SMART: Update every 5 minutes instead of every minute (less API calls)
        await asyncio.sleep(300)
        await update_data()

def output_worker():
    """Dedicated thread for non-blocking stdout operations"""
    while not stop_flag:
        try:
            # Check stop flag more frequently
            if stop_flag:
                break

            # Get first frame (blocking briefly)
            frame_data = output_buffer.get(timeout=0.005)
            if frame_data is None:
                break

            # Batch additional frames if available (non-blocking)
            batch = [frame_data]
            for _ in range(BATCH_SIZE - 1):
                try:
                    more = output_buffer.get_nowait()
                    if more is None:
                        break
                    batch.append(more)
                except queue.Empty:
                    break

            # Single write syscall for the batch
            sys.stdout.buffer.write(b"".join(batch))
            sys.stdout.buffer.flush()
            for _ in batch:
                output_buffer.task_done()
        except queue.Empty:
            continue
        except BrokenPipeError:
            break
        except Exception as e:
            logging.error(f"Output error: {e}")
            break

async def main_loop():
    """Main banner generation loop"""
    global stop_flag
    
    # Start output worker thread
    output_thread = threading.Thread(target=output_worker, daemon=True)
    output_thread.start()
    
    # Start periodic updates
    asyncio.create_task(periodic_updates())
    
    # Send header
    header = f"{WIDTH}x{HAUTEUR_BANDEAU}|{FPS}\n"
    sys.stdout.buffer.write(header.encode("ascii"))
    sys.stdout.buffer.flush()
    
    # Initialize renderer
    renderer = BannerRenderer()
    frame_count = 0
    
    logging.info("Banner generator started - targeting 25 FPS")
    
    # Simple moving window for FPS over 100 frames
    fps_window = []
    while not stop_flag:
        start_time = time.time()
        
        # Check stop flag more frequently
        if stop_flag:
            break
        
        # Render frame
        frame = renderer.render_frame()
        renderer.frame_count = frame_count
        
        # Check stop flag again after rendering
        if stop_flag:
            break
        
        # Queue frame for output
        try:
            frame_bytes = frame.tobytes()
            if not output_buffer.full():
                output_buffer.put(frame_bytes, block=False)
        except Exception as e:
            logging.error(f"Frame output error: {e}")
            break
        
        # Simplified timing: coarse sleep then yield once
        elapsed = time.time() - start_time
        sleep_time = FRAME_DELAY - elapsed
        if sleep_time > 0:
            # Coarse sleep (busy waits are disabled to reduce overhead)
            time.sleep(min(sleep_time, 0.003))
            remaining = FRAME_DELAY - (time.time() - start_time)
            if remaining > 0:
                await asyncio.sleep(remaining)
        
        frame_count += 1
        
        # Log averaged FPS every 100 frames for stability
        frame_time = time.time() - start_time
        fps_window.append(1.0 / max(frame_time, 1e-6))
        if len(fps_window) > 100:
            fps_window.pop(0)
        if frame_count % 100 == 0 and fps_window:
            avg_fps = sum(fps_window) / len(fps_window)
            performance_ratio = (avg_fps / FPS) * 100
            logging.info(f"Frame {frame_count}, Target FPS: {FPS}, Average FPS: {avg_fps:.1f} ({performance_ratio:.1f}%)")
            if avg_fps < FPS * 0.8:
                logging.warning("Performance below target! Consider reducing complexity or increasing CPU resources.")
    
    # Cleanup
    stop_flag = True
    if output_thread.is_alive():
        output_buffer.put(None)
        output_thread.join(timeout=1.0)

def signal_handler(signum, frame):
    """Handle interrupt signals gracefully"""
    global stop_flag
    logging.info(f"Signal {signum} received, shutting down gracefully...")
    stop_flag = True
    # Force exit for stubborn processes
    os._exit(0)

if __name__ == "__main__":
    # Set up signal handlers
    import signal
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    
    try:
        asyncio.run(main_loop())
    except KeyboardInterrupt:
        logging.info("Keyboard interrupt received, shutting down gracefully...")
        stop_flag = True
    except Exception as e:
        logging.error(f"Unexpected error: {e}")
        stop_flag = True
    finally:
        # Ensure cleanup happens
        stop_flag = True
        logging.info("Shutdown complete.")
        # Force exit if still running
        os._exit(0)
