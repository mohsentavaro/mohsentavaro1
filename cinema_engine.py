import asyncio
import base64
import hashlib
import json
import math
import os
import re
import shutil
import time
import wave
from pathlib import Path

import jdatetime
import numpy as np
from PIL import Image, ImageFilter

# بارگذاری تنبل مدل سبک u2netp برای جداسازی سوژه (افکت 2.5D متن پشت سوژه)
_REMBG_SESSION = None
_REMBG_CHECKED = False
HAS_REMBG = False

_FALLBACK_VALID_TAGS = ("خبر شیراز", "فوری", "اقتصادی", "ورزشی", "سیاسی", "خبر ایران")
_FALLBACK_STOPWORDS = {
    "در", "به", "از", "با", "بر", "تا", "برای", "را", "که", "و", "یا", "اما", "یک", "دو", "سه",
    "این", "آن", "هم", "است", "شد", "شدند", "شود", "می", "باید", "همه", "کل", "روی", "توی",
    "بین", "پس", "پیش", "بعد", "قبل", "چند", "هیچ", "خود", "اگر", "چرا", "امروز", "فردا", "خبر",
}
_NUM_TRIGGER_RE = re.compile(r"([0-9۰-۹]+|میلیون|میلیارد|تومان|ریال|درصد|دلار|طلا|هزار|سکه|بن\s|بُن)")


def _get_rembg_session():
    global _REMBG_SESSION, _REMBG_CHECKED, HAS_REMBG
    if _REMBG_CHECKED:
        return _REMBG_SESSION
    _REMBG_CHECKED = True
    try:
        import rembg
        _REMBG_SESSION = rembg.new_session("u2netp")
        HAS_REMBG = True
    except Exception as e:
        print(f"[cinema_engine] rembg unavailable (3D card fallback): {e}")
        _REMBG_SESSION = None
        HAS_REMBG = False
    return _REMBG_SESSION


# ==================== ۱. طراحی صدای چندلایه (Boom + Whoosh + Ping + Tick + Click) ====================
def _write_stereo_wav(out_wav: str, sig: np.ndarray, sr: int = 44100):
    pcm = (np.clip(sig, -0.94, 0.94) * 32767.0).astype(np.int16)
    stereo = np.column_stack([pcm, pcm]).ravel() if pcm.ndim == 1 else pcm.ravel()
    with wave.open(out_wav, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(stereo.tobytes())


def generate_sfx_boom_riser(out_wav: str, dur: float = 0.65):
    """ضربه سینمایی عمیق در ثانیه 0.0 برای قفل کردن گوش مخاطب در اکسپلور."""
    sr = 44100
    n = int(sr * dur)
    t = np.linspace(0, dur, n, endpoint=False, dtype=np.float32)
    boom = np.exp(-6.5 * t) * np.sin(2 * np.pi * (105.0 - 65.0 * (t / dur)) * t)
    rng = np.random.default_rng(101)
    noise = rng.normal(0.0, 1.0, n).astype(np.float32)
    k = np.hanning(26).astype(np.float32)
    k /= np.sum(k)
    air = np.convolve(noise, k, mode="same")
    air /= max(1e-5, float(np.max(np.abs(air))))
    shimmer = np.exp(-10.0 * t) * np.sin(2 * np.pi * 520.0 * t) * 0.14
    sig = 0.62 * boom + 0.34 * air * np.exp(-4.0 * t) + shimmer
    _write_stereo_wav(out_wav, sig, sr)


def generate_sfx_whoosh(out_wav: str, dur: float = 0.34):
    """افکت Whoosh استریوی پرانرژی روی کات‌های بین خبرها."""
    sr = 44100
    n = int(sr * dur)
    t = np.linspace(0, dur, n, endpoint=False, dtype=np.float32)
    peak = 0.34
    env = np.where(
        t < dur * peak,
        (t / (dur * peak)) ** 1.5,
        np.exp(-4.8 * ((t - dur * peak) / max(1e-4, dur * (1.0 - peak)))),
    ).astype(np.float32)
    rng = np.random.default_rng(303)
    noise = rng.normal(0.0, 1.0, n).astype(np.float32)
    k1 = np.hanning(12).astype(np.float32)
    k1 /= np.sum(k1)
    k2 = np.hanning(64).astype(np.float32)
    k2 /= np.sum(k2)
    air = np.convolve(noise, k1, mode="same") - np.convolve(noise, k2, mode="same")
    air /= max(1e-5, float(np.max(np.abs(air))))
    sub = np.sin(2 * np.pi * np.cumsum(140.0 - 85.0 * (t / dur)) / sr)
    sig = env * (0.50 * air + 0.34 * sub)
    pan_l = np.sqrt(np.clip(1.0 - 0.55 * (t / dur), 0.25, 1.0))
    pan_r = np.sqrt(np.clip(0.45 + 0.55 * (t / dur), 0.25, 1.0))
    _write_stereo_wav(out_wav, np.column_stack([sig * pan_l, sig * pan_r]), sr)


def generate_sfx_number_ping(out_wav: str, dur: float = 0.32):
    """پینگ شیشه‌ای ظریف برای اسلایدهای دارای عدد، قیمت یا آمار."""
    sr = 44100
    n = int(sr * dur)
    t = np.linspace(0, dur, n, endpoint=False, dtype=np.float32)
    env = (1.0 - np.exp(-160.0 * t)) * np.exp(-11.5 * t)
    sig = env * (
        0.45 * np.sin(2 * np.pi * 1568.0 * t)
        + 0.28 * np.sin(2 * np.pi * 2349.0 * t)
        + 0.14 * np.sin(2 * np.pi * 3136.0 * t)
    )
    _write_stereo_wav(out_wav, sig, sr)


def generate_sfx_ui_click(out_wav: str, dur: float = 0.14):
    """کلیک لمسی دقیق در لحظه تبدیل «فالو کنید +» به «دنبال شد»."""
    sr = 44100
    n = int(sr * dur)
    t = np.linspace(0, dur, n, endpoint=False, dtype=np.float32)
    pop = np.exp(-42.0 * t) * np.sin(2 * np.pi * (920.0 + 480.0 * np.exp(-60.0 * t)) * t)
    chime = np.exp(-18.0 * np.maximum(0.0, t - 0.02)) * np.sin(2 * np.pi * 1318.0 * t) * (t >= 0.02)
    _write_stereo_wav(out_wav, 0.52 * pop + 0.32 * chime, sr)


def generate_sfx_tick_bed(out_wav: str, total_dur: float):
    """تیک ساعت خبری بسیار ظریف (120 BPM) زیر موزیک برای حفظ ریتم و تمرکز."""
    sr = 44100
    n = int(sr * max(2.0, total_dur))
    sig = np.zeros(n, dtype=np.float32)
    tick_len = int(sr * 0.022)
    tt = np.linspace(0, 0.022, tick_len, endpoint=False, dtype=np.float32)
    tick_hi = np.exp(-140.0 * tt) * np.sin(2 * np.pi * 1950.0 * tt) * 0.24
    tick_lo = np.exp(-160.0 * tt) * np.sin(2 * np.pi * 1350.0 * tt) * 0.14
    pos, idx = 0.0, 0
    while pos + 0.03 < total_dur:
        s0 = int(pos * sr)
        if s0 + tick_len < n:
            sig[s0:s0 + tick_len] += tick_hi if (idx % 2 == 0) else tick_lo
        pos += 0.50
        idx += 1
    _write_stereo_wav(out_wav, sig, sr)


# ==================== ۲. کادربندی هوشمند عکس (بدون زوم اضافی) + جداسازی سوژه 2.5D ====================
def _fit_cover_pil(im: Image.Image, tw: int, th: int, y_bias: float = 0.28) -> Image.Image:
    iw, ih = im.size
    scale = max(tw / max(1, iw), th / max(1, ih))
    nw, nh = max(tw, int(round(iw * scale))), max(th, int(round(ih * scale)))
    resized = im.resize((nw, nh), Image.Resampling.LANCZOS)
    x0 = max(0, (nw - tw) // 2)
    y0 = max(0, min(nh - th, int((nh - th) * y_bias)))
    return resized.crop((x0, y0, x0 + tw, y0 + th))


def extract_subject_cutout_sync(photo_path: str, work_dir: str, idx: int) -> dict:
    """
    کادربندی استاندارد بدون زوم و برش دوگانه:
    - orig_path: عکس کامل با نسبت اصلی (برای کارت ۳ بعدی، مونتاژ و پس‌زمینه تار)
    - hero_path: کادر متناسب ۱۰۸۰×۸۲۰ (نسبت ۴:۳ دقیقاً هم‌اندازه پنجره دید)
    - fg_path: سوژه جداشده از همان ۱۰۸۰×۸۲۰ برای افکت دقیق «متن پشت سوژه (2.5D)»
    """
    if not photo_path or not os.path.exists(photo_path):
        return {"orig_path": "", "hero_path": "", "fg_path": "", "has_depth": False}

    orig_path = os.path.join(work_dir, f"orig_{idx:02d}.jpg")
    hero_path = os.path.join(work_dir, f"hero_{idx:02d}.jpg")
    fg_path = os.path.join(work_dir, f"fg_{idx:02d}.png")

    try:
        im = Image.open(photo_path).convert("RGB")
        orig_copy = im.copy()
        orig_copy.thumbnail((1400, 1400), Image.Resampling.LANCZOS)
        orig_copy.save(orig_path, "JPEG", quality=92)

        hw, hh = 1080, 820
        hero_im = _fit_cover_pil(im, hw, hh, y_bias=0.28)
        hero_im.save(hero_path, "JPEG", quality=92)
    except Exception:
        return {"orig_path": "", "hero_path": "", "fg_path": "", "has_depth": False}

    sess = _get_rembg_session()
    if sess is None:
        return {"orig_path": orig_path, "hero_path": hero_path, "fg_path": "", "has_depth": False}

    try:
        import rembg
        small_in = hero_im.resize((540, 410), Image.Resampling.LANCZOS)
        cut_small = rembg.remove(small_in, session=sess)
        alpha_s = cut_small.split()[-1]
        alpha_arr = np.array(alpha_s, dtype=np.uint8)
        fg_mask = alpha_arr > 155
        fg_ratio = float(np.mean(fg_mask))
        mean_fg_alpha = float(np.mean(alpha_arr[fg_mask])) if np.any(fg_mask) else 0.0

        if 0.10 <= fg_ratio <= 0.72 and mean_fg_alpha >= 195.0:
            mid_zone_ratio = float(np.mean(fg_mask[45:290, 90:450]))
            if mid_zone_ratio >= 0.12:
                alpha_full = alpha_s.resize((hw, hh), Image.Resampling.BILINEAR).filter(ImageFilter.GaussianBlur(1.2))
                fg_rgba = hero_im.convert("RGBA")
                fg_rgba.putalpha(alpha_full)
                fg_rgba.save(fg_path, "PNG")
                return {"orig_path": orig_path, "hero_path": hero_path, "fg_path": fg_path, "has_depth": True}
    except Exception as e:
        print(f"[cinema_engine] cutout skipped for slide {idx}: {e}")

    return {"orig_path": orig_path, "hero_path": hero_path, "fg_path": "", "has_depth": False}

# ==================== ۳. سناریوی محاوره‌ای + تله کنجکاوی Cold Open ====================
def _default_smart_tag(text: str, existing: str = "") -> str:
    t = re.sub(r"(خبرگزاری\s+فارس|خلیج\s+فارس|زبان\s+فارسی)", " ", text or "")
    if any(k in t for k in ("شیراز", "فارس", "صدرا", "مرودشت", "کازرون", "جهرم", "فسا", "معالی", "قصردشت")):
        return "خبر شیراز"
    if any(k in (text or "") for k in ("فوری", "هشدار", "تعطیل", "زلزله", "حریق", "آتش", "تصادف", "سرما", "بارش")):
        return "فوری"
    if any(k in (text or "") for k in ("دلار", "طلا", "تومان", "میلیون", "یارانه", "حقوق", "کارگر", "بن ", "بُن", "قیمت")):
        return "اقتصادی"
    if any(k in (text or "") for k in ("فوتبال", "لیگ", "تیم ملی", "فجر", "ورزش", "کشتی", "قهرمان")):
        return "ورزشی"
    if any(k in (text or "") for k in ("دولت", "مجلس", "وزیر", "رئیس", "مذاکره", "تحریم", "قانون")):
        return "سیاسی"
    return existing if existing in _FALLBACK_VALID_TAGS else "خبر ایران"


def _default_heur_kws(headline: str) -> list:
    words = [w.strip("«»\"'،؛:!.؟?()-—/") for w in (headline or "").split()]
    cands = [w for w in words if len(w) >= 3 and w not in _FALLBACK_STOPWORDS]
    cands.sort(key=lambda w: (any(c.isdigit() or c in "۰۱۲۳۴۵۶۷۸۹" for c in w), len(w)), reverse=True)
    return cands[:2]


async def prepare_cinema_editorial(session, items: list, helpers: dict) -> dict:
    call_gemini = helpers["call_gemini"]
    get_keys = helpers["get_keys"]
    strip_emojis = helpers["strip_emojis"]
    smart_trunc = helpers["smart_truncate"]
    apply_pron = helpers["apply_pron"]
    diacritize = helpers["diacritize"]
    smart_tag = helpers.get("smart_tag") or _default_smart_tag
    heur_kws = helpers.get("heur_kws") or _default_heur_kws
    valid_tags = helpers.get("valid_tags") or _FALLBACK_VALID_TAGS
    stopwords = helpers.get("stopwords") or _FALLBACK_STOPWORDS
    to_fa = helpers["to_fa"]

    selected = items[:6]
    n = len(selected)
    base_displays = [
        (it.get("headline", "").strip() if it.get("exact_lock") else smart_trunc(it.get("headline", "").strip(), 96))
        for it in selected
    ]

    manual_idx = next((i + 1 for i, it in enumerate(selected) if it.get("is_intro")), None)
    half_start = (n // 2) + 1 if n >= 3 else 1
    target_scope = f"دقیقاً درباره خبر شماره {manual_idx}" if manual_idx else f"دقیقاً درباره داغ‌ترین خبر بین شماره‌های {half_start} تا {n}"
    target_num_fa = to_fa(str(manual_idx or min(n, max(2, half_start))))

    ai_data = {}
    if get_keys() and n > 0:
        numbered = "\n".join(f"{i + 1}. {d}" for i, d in enumerate(base_displays))
        prompt = (
            "تو سردبیر وایرال‌ساز ریلزهای خبری اینستاگرام @shirazlastnews هستی. "
            "این خبرها را برای یک ریلز سریع، لاکچری و پرانرژی آماده کن و فقط یک JSON معتبر بدون مارک‌داون برگردان:\n"
            "{\n"
            f'  "cold_open_spoken": "یک جمله محاوره‌ای، کوبنده و تله کنجکاوی (۶ تا ۹ کلمه با اعراب‌گذاری دقیق فارسی) {target_scope} که مخاطب را مجبور کند تا آخر بماند — مثال: خَبَرِ سِوُم مُستَقیم رویِ جیبِ هَمِه‌مون اَثَر می‌ذارِه، اَمّا اوّل اینو بِبین! (هرگز از عبارت کلیشه‌ای ۶۰ ثانیه با اخبار استفاده نکن)",\n'
            '  "cold_open_visual": "قلاب کوتاه و کوبنده ۳ تا ۵ کلمه‌ای برای چاپ درشت روی تصویر در ثانیه اول (با ! تمام شود)",\n'
            '  "cold_open_keywords": ["۱ تا ۲ کلمه کلیدی داخل cold_open_visual برای هایلایت قرمز"],\n'
            '  "outro_question": "یک سؤال کوتاه و بحث‌برانگیز مرتبط با داغ‌ترین خبر همین بسته برای گرفتن کامنت (حداکثر ۹ کلمه)",\n'
            '  "items": [\n'
            "    {\n"
            '      "tag": "دقیقاً یکی از: خبر شیراز | فوری | اقتصادی | ورزشی | سیاسی | خبر ایران",\n'
            '      "backdrop_word": "فقط ۱ یا ۲ کلمه کوتاه و کوبنده (حداکثر ۱۳ کاراکتر) برای چاپ غول‌پیکر پشتِ سوژه (مثلاً: هشدار فوری، بن کارگری، تعطیلی، شیراز، طلا و ارز)",\n'
            '      "keywords": ["۱ تا ۲ کلمه کلیدی که دقیقاً عیناً داخل متن خبر هستند (حرف اضافه نباشد)"],\n'
            '      "spoken_text": "بازنویسی کوتاه، روان، محاوره‌ایِ شیک و پرانرژی همین خبر (۷ تا ۱۲ کلمه با اعراب‌گذاری دقیق فارسی ـَ ـِ ـُ ـّ و تبدیل اعداد به حروف فارسی) برای گویندگی سریع و طبیعی؛ واقعیت و اعداد خبر تحریف نشود"\n'
            "    }\n"
            "  ]\n"
            "}\n"
            "نکته برچسب tag: فقط اگر خبر واقعاً مربوط به شیراز یا شهرهای استان فارس است «خبر شیراز» بزن (خلیج فارس و خبرگزاری فارس محلی نیستند).\n\n"
            f"خبرها:\n{numbered}"
        )
        raw = await call_gemini(session, prompt, temperature=0.35)
        m = re.search(r"\{.*\}", raw or "", re.S)
        if m:
            try:
                parsed = json.loads(m.group(0))
                if isinstance(parsed, dict):
                    ai_data = parsed
            except Exception:
                ai_data = {}

    ai_items = ai_data.get("items") if isinstance(ai_data.get("items"), list) else []
    out_items = []
    for idx, it in enumerate(selected):
        disp = base_displays[idx]
        ai_it = ai_items[idx] if idx < len(ai_items) and isinstance(ai_items[idx], dict) else {}

        tag = strip_emojis(ai_it.get("tag", ""))
        if tag not in valid_tags:
            tag = smart_tag(disp, it.get("tag", ""))

        disp_norm = [w.strip("«»\"'،؛:!.؟?()-—/") for w in disp.split()]
        kws = []
        for kw in (ai_it.get("keywords") or []):
            for part in strip_emojis(str(kw)).split():
                p = part.strip("«»\"'،؛:!.؟?()-—/")
                if len(p) >= 2 and p not in stopwords and p in disp_norm and p not in kws:
                    kws.append(p)
        if not kws:
            kws = heur_kws(disp)
        kws = kws[:2]

        bd_word = strip_emojis(ai_it.get("backdrop_word", "")).strip()
        if not bd_word or len(bd_word) > 16:
            bd_word = kws[0] if kws else tag

        if it.get("exact_lock"):
            spoken = await diacritize(session, disp)
        else:
            sp_ai = strip_emojis(ai_it.get("spoken_text", ""))
            spoken = apply_pron(sp_ai) if (sp_ai and len(sp_ai.split()) >= 4) else await diacritize(session, disp)

        out_items.append({
            "display_headline": disp,
            "spoken_text": spoken or disp,
            "tag": tag,
            "keywords": kws,
            "backdrop_word": bd_word,
            "has_number": bool(_NUM_TRIGGER_RE.search(disp)),
        })

    cold_spoken = apply_pron(strip_emojis(ai_data.get("cold_open_spoken", "")))
    if not cold_spoken or len(cold_spoken.split()) < 4:
        cold_spoken = f"خَبَرِ {target_num_fa} مُستَقیم بِه تو مَربوطِه، اَمّا اوّل اینو بِبین!"

    cold_visual = strip_emojis(ai_data.get("cold_open_visual", ""))
    if not cold_visual or len(cold_visual.split()) < 2 or len(cold_visual) > 48:
        pick_disp = base_displays[(manual_idx - 1) if manual_idx else min(n - 1, max(0, half_start - 1))] if n else "خبرهای داغ امروز"
        cold_visual = " ".join(pick_disp.split()[:5]).strip(" ،؛:-") + "!"
    elif not cold_visual.endswith(("!", "؟")):
        cold_visual += "!"

    cold_kws = [
        p.strip("«»\"'،؛:!.؟?()-—/")
        for kw in (ai_data.get("cold_open_keywords") or [])
        for p in strip_emojis(str(kw)).split()
        if len(p.strip("«»\"'،؛:!.؟?()-—/")) >= 2 and p.strip("«»\"'،؛:!.؟?()-—/") not in stopwords
    ][:2] or heur_kws(cold_visual)

    outro_q = strip_emojis(ai_data.get("outro_question", ""))
    if not outro_q or len(outro_q) > 68:
        outro_q = "کدوم خبر امروز مهم‌تر بود؟ شماره‌شو کامنت کن!"

    return {
        "items": out_items,
        "cold_open_spoken": cold_spoken,
        "cold_open_visual": cold_visual,
        "cold_open_keywords": cold_kws,
        "outro_question": outro_q,
    }


# ==================== ۴. میکس صدای چندلایه استودیویی (بدون خوردگی اول و آخر کلام) ====================
async def prepare_cinema_audio(session, editorial: dict, work_dir: str, helpers: dict) -> dict:
    synth_tts = helpers["synth_tts"]
    run_ffmpeg = helpers["run_ffmpeg"]
    probe_dur = helpers["probe_dur"]
    get_audio_track = helpers["get_audio_track"]
    to_fa = helpers["to_fa"]
    apply_pron = helpers["apply_pron"]
    tts_cache = helpers["tts_cache"]
    tmp_root = helpers["tmp_root"]
    config = helpers["config"]
    has_dedicated = helpers["has_dedicated"]
    el_key = helpers["el_key"]
    el_voice = helpers["el_voice"]
    gem_keys = helpers["get_keys"]()

    ed_items = editorial.get("items") or []
    ordinals = ["اوّل؛", "دُوُم؛", "سِوُم؛", "چَهارُم؛", "پَنجُم؛", "شِشُم؛"]
    voice_prof = config.get("tts_profile", "studio_baritone")
    voice_title_fa = "گوینده زن" if voice_prof == "studio_anchor_f" else "گوینده مرد"

    segments = [("قلاب شروع", editorial.get("cold_open_spoken", ""), False, False)]
    for idx, ed in enumerate(ed_items):
        ord_p = ordinals[idx] if idx < len(ordinals) else f"خَبَرِ {idx + 1}؛"
        sp = apply_pron(ed.get("spoken_text") or ed.get("display_headline") or "")
        segments.append((f"خبر {to_fa(str(idx + 1))}", f"{ord_p} {sp}.", False, bool(ed.get("has_number"))))
    segments.append(("پایان", "بَرایِ خَبَرهایِ بَعدی فالو کُن و نَظَرِتو کامِنت بِذار.", True, False))

    sfx_boom = os.path.join(work_dir, "sfx_boom.wav")
    sfx_whoosh = os.path.join(work_dir, "sfx_whoosh.wav")
    sfx_ping = os.path.join(work_dir, "sfx_ping.wav")
    sfx_click = os.path.join(work_dir, "sfx_click.wav")
    generate_sfx_boom_riser(sfx_boom, dur=0.55)
    generate_sfx_whoosh(sfx_whoosh, dur=0.34)
    generate_sfx_number_ping(sfx_ping, dur=0.32)
    generate_sfx_ui_click(sfx_click, dur=0.14)

    locked_engine = ""
    seg_wavs = []
    seg_durs = []
    seg_speech_spans = []

    for k, (seg_label, sc_txt, cacheable, has_num) in enumerate(segments):
        w_p = os.path.join(work_dir, f"cin_nar_{k:02d}.wav")
        dur, eng, err_msg, cache_key = 0.0, "", "", None

        if cacheable:
            eng_hint = locked_engine or ("ElevenLabs" if el_key else ("Gemini TTS" if gem_keys else "Edge TTS"))
            ck = hashlib.md5(f"cin4|{eng_hint}|{voice_prof}|{el_voice}|{sc_txt}".encode("utf-8")).hexdigest()
            cached_p = tts_cache.get(ck)
            if cached_p and os.path.exists(cached_p) and os.path.getsize(cached_p) > 2000:
                shutil.copy(cached_p, w_p)
                dur = probe_dur(w_p)
                eng = eng_hint
            cache_key = ck

        if dur <= 0.3:
            if k > 0:
                await asyncio.sleep(1.8 if (locked_engine == "Gemini TTS" or (not locked_engine and not el_key)) else 0.35)
            dur, eng, err_msg = await synth_tts(
                session, sc_txt, w_p, work_dir,
                already_diacritized=True, lock_engine=locked_engine,
            )
            if dur > 0.3 and cacheable and cache_key and os.path.exists(w_p):
                cfile = os.path.join(tmp_root, f"tts_cache_{cache_key}.wav")
                try:
                    shutil.copy(w_p, cfile)
                    tts_cache[cache_key] = cfile
                except Exception:
                    pass

        if dur <= 0.3 or not os.path.exists(w_p):
            if has_dedicated:
                raise RuntimeError(
                    f"تولید صدای اختصاصی روی بخش «{seg_label}» متوقف شد تا ویدیو خراب نشود.\n"
                    f"دلیل دقیق: {err_msg or 'سهمیه روزانه صدای Gemini TTS پر شده است.'}\n"
                    "💡 کلیدهای رایگان بیشتر (از پروژه‌های جداگانه) را با کاما داخل GEMINI_API_KEY_2 اضافه کنید."
                )
            sil = os.path.join(work_dir, f"cin_sil_{k:02d}.wav")
            def_d = 2.4 if k == 0 else (2.6 if k == len(segments) - 1 else 3.4)
            run_ffmpeg(["ffmpeg", "-y", "-f", "lavfi", "-t", f"{def_d:.2f}", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100", sil])
            seg_wavs.append(sil)
            seg_durs.append(def_d)
            seg_speech_spans.append((0.15, def_d - 0.3))
            continue

        if not locked_engine and eng:
            locked_engine = eng

        brisk_p = os.path.join(work_dir, f"cin_brisk_{k:02d}.wav")
        run_ffmpeg(["ffmpeg", "-y", "-i", w_p, "-af", "atempo=1.05", "-ar", "44100", "-ac", "2", brisk_p])
        brisk_dur = probe_dur(brisk_p) or dur

        padded = os.path.join(work_dir, f"cin_pad_{k:02d}.wav")
        if k == 0:
            # حذف کامل سقف برش + ۱۸۰ms فاصله از ضربه اول تا کلمه ابتدایی و انتهایی کامل شنیده شوند
            delay_ms = 180
            target_d = max(2.4, brisk_dur + (delay_ms / 1000.0) + 0.40)
            run_ffmpeg([
                "ffmpeg", "-y", "-i", brisk_p, "-i", sfx_boom,
                "-filter_complex",
                f"[0:a]adelay={delay_ms}|{delay_ms},volume=2.1,apad=whole_dur={target_d:.2f}[v];"
                f"[1:a]volume=0.85,apad=whole_dur={target_d:.2f}[s1];"
                f"[v][s1]amix=inputs=2:duration=longest:dropout_transition=0[out]",
                "-map", "[out]", "-ar", "44100", "-ac", "2", "-t", f"{target_d:.2f}", padded,
            ])
            seg_speech_spans.append((delay_ms / 1000.0, brisk_dur))
        elif k == len(segments) - 1:
            # حذف کامل سقف برش + ۰.۶۵s تنفس انتهایی تا پایان کلام هرگز قطع نشود
            delay_ms = 160
            target_d = max(2.8, brisk_dur + (delay_ms / 1000.0) + 0.65)
            click_ms = int(target_d * 0.48 * 1000)
            run_ffmpeg([
                "ffmpeg", "-y", "-i", brisk_p, "-i", sfx_whoosh, "-i", sfx_click,
                "-filter_complex",
                f"[0:a]adelay={delay_ms}|{delay_ms},volume=3.0,apad=whole_dur={target_d:.2f}[v];"
                f"[1:a]volume=1.55,apad=whole_dur={target_d:.2f}[s1];"
                f"[2:a]adelay={click_ms}|{click_ms},volume=2.0,apad=whole_dur={target_d:.2f}[s2];"
                f"[v][s1][s2]amix=inputs=3:duration=longest:dropout_transition=0[out]",
                "-map", "[out]", "-ar", "44100", "-ac", "2", "-t", f"{target_d:.2f}", padded,
            ])
            seg_speech_spans.append((delay_ms / 1000.0, brisk_dur))
        else:
            delay_ms = 150
            target_d = max(3.0, brisk_dur + (delay_ms / 1000.0) + 0.35)
            if has_num:
                run_ffmpeg([
                    "ffmpeg", "-y", "-i", brisk_p, "-i", sfx_whoosh, "-i", sfx_ping,
                    "-filter_complex",
                    f"[0:a]adelay={delay_ms}|{delay_ms},volume=3.0,apad=whole_dur={target_d:.2f}[v];"
                    f"[1:a]volume=1.55,apad=whole_dur={target_d:.2f}[s1];"
                    f"[2:a]adelay=420|420,volume=1.30,apad=whole_dur={target_d:.2f}[s2];"
                    f"[v][s1][s2]amix=inputs=3:duration=longest:dropout_transition=0[out]",
                    "-map", "[out]", "-ar", "44100", "-ac", "2", "-t", f"{target_d:.2f}", padded,
                ])
            else:
                run_ffmpeg([
                    "ffmpeg", "-y", "-i", brisk_p, "-i", sfx_whoosh,
                    "-filter_complex",
                    f"[0:a]adelay={delay_ms}|{delay_ms},volume=2.0,apad=whole_dur={target_d:.2f}[v];"
                    f"[1:a]volume=1.20,apad=whole_dur={target_d:.2f}[s1];"
                    f"[v][s1]amix=inputs=2:duration=longest:dropout_transition=0[out]",
                    "-map", "[out]", "-ar", "44100", "-ac", "2", "-t", f"{target_d:.2f}", padded,
                ])
            seg_speech_spans.append((delay_ms / 1000.0, brisk_dur))

        actual_d = probe_dur(padded) or target_d
        seg_wavs.append(padded)
        seg_durs.append(actual_d)

    total_sec = sum(seg_durs)
    list_f = os.path.join(work_dir, "cin_nar_list.txt")
    with open(list_f, "w") as f:
        for sw in seg_wavs:
            f.write(f"file '{sw}'\n")
    voice_sfx_full = os.path.join(work_dir, "cin_voice_sfx.wav")
    run_ffmpeg(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", list_f, "-c", "copy", voice_sfx_full])
    full_voice_dur = probe_dur(voice_sfx_full) or total_sec
    if full_voice_dur > total_sec:
        seg_durs[-1] += (full_voice_dur - total_sec)
        total_sec = full_voice_dur

    pulses = []
    try:
        with wave.open(voice_sfx_full, "rb") as wf:
            raw = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32)
            if wf.getnchannels() == 2:
                raw = raw.reshape(-1, 2).mean(axis=1)
            step = max(1, wf.getframerate() // 25)
            for pos in range(0, len(raw), step):
                chunk = raw[pos:pos + step]
                rms = float(np.sqrt(np.mean(chunk * chunk))) / 7800.0 if len(chunk) else 0.0
                pulses.append(round(min(1.0, max(0.12, rms)), 3))
    except Exception:
        pulses = []

    tick_bed = os.path.join(work_dir, "sfx_tick_bed.wav")
    generate_sfx_tick_bed(tick_bed, total_sec + 1.0)
    bg_music = get_audio_track(work_dir, total_sec + 2.0, mode="hologram")
    mixed_wav = os.path.join(work_dir, "cin_master_mix.wav")
    run_ffmpeg([
        "ffmpeg", "-y",
        "-i", voice_sfx_full,
        "-stream_loop", "-1", "-i", bg_music,
        "-i", tick_bed,
        "-filter_complex",
        "[0:a]volume=2.75[v];[1:a]volume=0.45[m];[2:a]volume=0.32[tk];"
        "[v][m][tk]amix=inputs=3:duration=first:dropout_transition=1,alimiter=limit=0.95[out]",
        "-map", "[out]", "-ar", "44100", "-ac", "2", "-t", f"{total_sec + 0.12:.2f}", mixed_wav,
    ])
    return {
        "audio_path": mixed_wav,
        "durs": seg_durs,
        "speech_spans": seg_speech_spans,
        "pulses": pulses,
        "narrated": True,
        "engine": f"{locked_engine or 'Gemini TTS'} - {voice_title_fa} (سینمایی 3D)",
    }

# ==================== ۵. موتور انیمیشن سینمایی تحت وب (کادر کامل بدون زوم + 2.5D + Light Sweep) ====================
def _font_uri(candidates: list) -> str:
    for p in candidates:
        if os.path.exists(p):
            return Path(p).resolve().as_uri()
    return ""


def _build_cinema_html(scene_data: dict, font_uris: dict) -> str:
    data_json = json.dumps(scene_data, ensure_ascii=False)
    vazir_b = font_uris.get("bold", "")
    vazir_r = font_uris.get("regular", "")
    lalezar = font_uris.get("display", "")

    return f"""<!DOCTYPE html>
<html lang="fa" dir="rtl">
<head>
<meta charset="utf-8" />
<style>
@font-face {{
  font-family: 'VazirBold';
  src: url('{vazir_b}') format('truetype');
  font-weight: 700;
}}
@font-face {{
  font-family: 'VazirReg';
  src: url('{vazir_r}') format('truetype');
  font-weight: 400;
}}
@font-face {{
  font-family: 'Lalezar';
  src: url('{lalezar}') format('truetype');
  font-weight: 400;
}}
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
html, body {{
  width: 1080px; height: 1920px; overflow: hidden;
  background: #070b14; color: #fff;
  font-family: 'VazirBold', sans-serif;
  -webkit-font-smoothing: antialiased;
}}
#stage {{
  position: relative; width: 1080px; height: 1920px;
  overflow: hidden; perspective: 1400px;
  background: radial-gradient(circle at 25% 20%, #0d2238 0%, #070b14 70%);
}}
#scene-wrap {{
  position: absolute; inset: 0;
  transform-style: preserve-3d;
  will-change: transform, filter;
}}
.bg-photo {{
  position: absolute; inset: -30px;
  background-size: cover; background-position: center;
  will-change: transform, filter;
}}
.bg-vignette {{
  position: absolute; inset: 0;
  background:
    linear-gradient(180deg, rgba(6,10,18,0.82) 0%, rgba(6,10,18,0.28) 25%, rgba(6,10,18,0.32) 60%, rgba(6,10,18,0.92) 86%, rgba(6,10,18,0.98) 100%);
  pointer-events: none;
}}
.orb {{
  position: absolute; border-radius: 50%; filter: blur(95px); opacity: 0.36;
  pointer-events: none; will-change: transform;
}}
/* استیج 2.5D Parallax در قاب دقیق ۱۰۸۰×۸۲۰ (بدون زوم اضافی روی عکس‌های افقی و عمودی) */
#depth-stage {{
  position: absolute; left: 0; top: 270px; width: 1080px; height: 820px;
  overflow: hidden; z-index: 5; display: none;
  -webkit-mask-image: linear-gradient(180deg, transparent 0%, #000 10%, #000 84%, transparent 100%);
  mask-image: linear-gradient(180deg, transparent 0%, #000 10%, #000 84%, transparent 100%);
}}
#depth-bg-sharp {{
  position: absolute; inset: 0;
  background-size: 100% 100%; background-position: center; background-repeat: no-repeat;
  will-change: transform;
}}
#depth-backdrop-text {{
  position: absolute; left: 30px; right: 30px; top: 46px;
  text-align: center; font-family: 'Lalezar', 'VazirBold', sans-serif;
  font-size: 158px; line-height: 0.98; letter-spacing: -1px;
  background: linear-gradient(180deg, #ffffff 0%, var(--accent, #38dafa) 88%);
  -webkit-background-clip: text; -webkit-text-fill-color: transparent;
  filter: drop-shadow(0 10px 30px var(--accent-glow, rgba(56,218,250,0.65)));
  z-index: 6;
}}
#depth-subject {{
  position: absolute; inset: 0;
  background-size: 100% 100%; background-position: center; background-repeat: no-repeat;
  z-index: 8; pointer-events: none; will-change: transform;
}}
/* کارت سه‌بعدی شیشه‌ای با نمایش کامل تصویر اصلی (بدون برش دوگانه) */
#card3d-wrap {{
  position: absolute; left: 66px; right: 66px; top: 325px; height: 690px;
  transform-style: preserve-3d; z-index: 7; display: none;
}}
#card3d-inner {{
  position: relative; width: 100%; height: 100%;
  border-radius: 34px; overflow: hidden;
  background: rgba(12, 18, 30, 0.78);
  border: 3px solid var(--accent, #38dafa);
  box-shadow: 0 32px 75px rgba(0,0,0,0.68), 0 0 42px var(--accent-glow, rgba(56,218,250,0.35));
}}
#card3d-img {{
  position: absolute; inset: 16px; border-radius: 24px;
  background-size: cover; background-position: center 28%;
  will-change: transform;
}}
.light-sweep {{
  position: absolute; top: -40%; bottom: -40%; width: 220px;
  background: linear-gradient(110deg, rgba(255,255,255,0) 0%, rgba(255,255,255,0.26) 50%, rgba(255,255,255,0) 100%);
  transform: rotate(18deg); pointer-events: none; z-index: 15;
}}
#lower-glass {{
  position: absolute; left: 64px; right: 64px; top: 1055px;
  min-height: 335px; border-radius: 32px; padding: 26px 34px 30px;
  background: rgba(11, 16, 28, 0.78);
  backdrop-filter: blur(22px) saturate(145%);
  -webkit-backdrop-filter: blur(22px) saturate(145%);
  border: 2.5px solid var(--accent, #38dafa);
  box-shadow: 0 24px 64px rgba(0,0,0,0.62), inset 0 1px 0 rgba(255,255,255,0.22);
  overflow: hidden; z-index: 12; display: none;
}}
.meta-row {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 22px; }}
.tag-pill {{
  background: linear-gradient(135deg, #e11d2e 0%, #b91020 100%);
  color: #fff; font-size: 27px; padding: 8px 26px; border-radius: 14px;
  box-shadow: 0 6px 20px rgba(225,29,46,0.45);
}}
.num-pill {{
  background: rgba(18, 26, 42, 0.88); color: #eef5ff;
  border: 2px solid var(--accent, #38dafa); font-size: 26px; padding: 7px 22px; border-radius: 14px;
}}
#headline-words {{
  display: flex; flex-wrap: wrap; gap: 10px 12px;
  align-items: center; justify-content: flex-start;
  font-size: 46px; line-height: 1.48; color: #fff;
  text-shadow: 0 4px 16px rgba(0,0,0,0.65);
}}
.w-tok {{ display: inline-block; padding: 2px 4px; border-radius: 10px; will-change: transform, opacity; }}
.w-hl {{
  background: linear-gradient(135deg, #e11d2e 0%, #c81224 100%);
  padding: 3px 16px; border-radius: 11px; box-shadow: 0 0 22px rgba(225,29,46,0.65);
}}
.w-active {{ color: #fde047; text-shadow: 0 0 18px rgba(253,224,71,0.75); }}
.w-hl.w-active {{ color: #fff; box-shadow: 0 0 28px rgba(250,204,21,0.85); }}

#cold-open {{ position: absolute; inset: 0; z-index: 18; display: none; }}
#cold-montage-box {{
  position: absolute; left: 72px; right: 72px; top: 245px; height: 470px;
  border-radius: 30px; overflow: hidden;
  border: 2.5px solid rgba(56,218,250,0.65);
  box-shadow: 0 24px 70px rgba(0,0,0,0.72); background: #0c1424;
}}
#cold-montage-img {{
  position: absolute; inset: 0;
  background-size: cover; background-position: center 28%; will-change: transform;
}}
#cold-card {{
  position: absolute; left: 66px; right: 66px; top: 760px;
  padding: 54px 44px 42px; border-radius: 36px; text-align: center;
  background: rgba(10, 16, 28, 0.82); backdrop-filter: blur(24px) saturate(150%);
  border: 3px solid #38dafa;
  box-shadow: 0 30px 90px rgba(0,0,0,0.75), 0 0 55px rgba(56,218,250,0.35); overflow: hidden;
}}
#cold-ribbon {{
  position: absolute; top: 724px; left: 50%; transform: translateX(-50%) skewX(-12deg);
  background: linear-gradient(135deg, #ef233c, #b80f20);
  padding: 12px 44px; border-radius: 10px; font-size: 32px;
  box-shadow: 0 12px 30px rgba(239,35,60,0.55); z-index: 20;
}}
#cold-ribbon span {{ display: inline-block; transform: skewX(12deg); }}
#cold-hook-text {{
  font-family: 'Lalezar', 'VazirBold', sans-serif; font-size: 74px; line-height: 1.24; color: #fff;
  display: flex; flex-wrap: wrap; justify-content: center; gap: 10px 14px; margin-bottom: 24px;
}}
#cold-sub {{ font-size: 34px; color: #facc15; margin-bottom: 16px; }}
#cold-meta {{ font-family: 'VazirReg', 'VazirBold', sans-serif; font-size: 28px; color: rgba(215,228,245,0.85); }}

#outro-layer {{ position: absolute; inset: 0; z-index: 18; display: none; }}
#outro-card {{
  position: absolute; left: 66px; right: 66px; top: 445px;
  padding: 46px 42px 50px; border-radius: 36px; text-align: center;
  background: rgba(10, 16, 28, 0.80); backdrop-filter: blur(24px) saturate(145%);
  border: 3px solid #38dafa;
  box-shadow: 0 32px 90px rgba(0,0,0,0.75), 0 0 48px rgba(56,218,250,0.30); overflow: hidden;
}}
#outro-q-box {{
  background: rgba(18, 28, 44, 0.85); border: 2px solid rgba(250,204,21,0.75);
  border-radius: 22px; padding: 20px 26px; margin-bottom: 34px;
}}
#outro-q-lbl {{ font-size: 26px; color: #facc15; margin-bottom: 8px; }}
#outro-q-txt {{ font-size: 34px; color: #fff; line-height: 1.4; }}
#outro-brand {{ font-family: 'Lalezar', sans-serif; font-size: 80px; margin-bottom: 12px; }}
#outro-sub {{ font-size: 31px; color: #d6e2f2; margin-bottom: 38px; }}
#follow-pill {{
  position: relative; display: flex; align-items: center; justify-content: space-between;
  width: 720px; height: 106px; margin: 0 auto; border-radius: 28px;
  background: rgba(185, 22, 36, 0.90); border: 3px solid #ff5c6c;
  box-shadow: 0 14px 36px rgba(214,24,34,0.45); overflow: hidden;
}}
#follow-pill.followed {{
  background: rgba(20, 148, 80, 0.92); border-color: #4ade80;
  box-shadow: 0 14px 36px rgba(34,197,94,0.45);
}}
.fp-half {{ flex: 1; text-align: center; font-size: 35px; color: #fff; }}
.fp-div {{ width: 2px; height: 54px; background: rgba(255,255,255,0.45); }}
#click-ripple {{
  position: absolute; width: 40px; height: 40px; border-radius: 50%;
  border: 6px solid rgba(255,255,255,0.92);
  left: 72%; top: 50%; transform: translate(-50%,-50%) scale(0.1);
  opacity: 0; pointer-events: none;
}}

#hud {{ position: absolute; inset: 0; pointer-events: none; z-index: 25; }}
#prog-bars {{ position: absolute; top: 184px; left: 66px; right: 66px; display: flex; gap: 12px; direction: ltr; }}
.pbar-track {{ flex: 1; height: 8px; border-radius: 6px; background: rgba(255,255,255,0.24); overflow: hidden; }}
.pbar-fill {{ height: 100%; width: 0%; border-radius: 6px; background: #fff; }}
#hud-row {{
  position: absolute; top: 218px; left: 66px; right: 66px;
  display: flex; align-items: center; justify-content: space-between; direction: ltr;
}}
#brand-left {{ display: flex; align-items: center; gap: 14px; }}
#brand-logo {{ height: 54px; width: auto; filter: drop-shadow(0 4px 12px rgba(0,0,0,0.7)); }}
#brand-handle {{ font-size: 27px; color: rgba(245,248,255,0.92); text-shadow: 0 3px 10px rgba(0,0,0,0.8); }}
#eq-bars {{ display: flex; align-items: center; gap: 6px; height: 52px; }}
.eq-b {{
  width: 6px; height: 14px; border-radius: 4px;
  background: var(--accent, #38dafa); box-shadow: 0 0 12px var(--accent-glow, rgba(56,218,250,0.75));
}}
#counter-pill {{
  background: rgba(12, 18, 30, 0.80); backdrop-filter: blur(12px);
  border: 2.5px solid var(--accent, #38dafa); border-radius: 30px;
  padding: 8px 28px; font-size: 30px; color: #fff;
}}
#footer-label {{
  position: absolute; top: 1435px; left: 0; right: 0; text-align: center;
  font-family: 'VazirReg', 'VazirBold', sans-serif; font-size: 25px;
  color: rgba(226,236,248,0.86); text-shadow: 0 2px 10px rgba(0,0,0,0.9);
}}
#whip-streak {{
  position: absolute; top: -10%; bottom: -10%; width: 160px;
  background: linear-gradient(90deg, transparent, var(--accent, #38dafa), rgba(255,255,255,0.9), transparent);
  transform: skewX(-16deg); opacity: 0; z-index: 35; pointer-events: none;
}}
#flash-overlay {{ position: absolute; inset: 0; background: #fff; opacity: 0; z-index: 36; pointer-events: none; }}
#grain {{
  position: absolute; inset: -60px; z-index: 40; pointer-events: none; opacity: 0.05;
  background-image: url("data:image/svg+xml,%3Csvg viewBox='0 0 200 200' xmlns='http://www.w3.org/2000/svg'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='0.85' numOctaves='2' stitchTiles='stitch'/%3E%3C/filter%3E%3Crect width='100%25' height='100%25' filter='url(%23n)'/%3E%3C/svg%3E");
  background-size: 220px 220px;
}}
</style>
</head>
<body>
<div id="stage">
  <div id="scene-wrap">
    <div id="bg-layer" class="bg-photo"></div>
    <div class="orb" id="orb1" style="width:520px;height:520px;left:-80px;top:160px;background:#38dafa;"></div>
    <div class="orb" id="orb2" style="width:480px;height:480px;right:-80px;bottom:320px;background:#f5c62e;"></div>
    <div class="bg-vignette"></div>

    <div id="depth-stage">
      <div id="depth-bg-sharp"></div>
      <div id="depth-backdrop-text"></div>
      <div id="depth-subject"></div>
    </div>

    <div id="card3d-wrap">
      <div id="card3d-inner">
        <div id="card3d-img"></div>
        <div class="light-sweep" id="sweep-card"></div>
      </div>
    </div>

    <div id="lower-glass">
      <div class="light-sweep" id="sweep-lower"></div>
      <div class="meta-row">
        <div class="tag-pill" id="slide-tag">خبر شیراز</div>
        <div class="num-pill" id="slide-num">خبر ۰۱</div>
      </div>
      <div id="headline-words"></div>
    </div>
  </div>

  <div id="cold-open">
    <div id="cold-montage-box"><div id="cold-montage-img"></div></div>
    <div id="cold-ribbon"><span>● بولتین فوری</span></div>
    <div id="cold-card">
      <div class="light-sweep" id="sweep-cold"></div>
      <div id="cold-hook-text"></div>
      <div id="cold-sub"></div>
      <div id="cold-meta"></div>
    </div>
  </div>

  <div id="outro-layer">
    <div id="outro-card">
      <div class="light-sweep" id="sweep-outro"></div>
      <div id="outro-q-box">
        <div id="outro-q-lbl">نظر شما در کامنت‌ها:</div>
        <div id="outro-q-txt"></div>
      </div>
      <div id="outro-brand">آخرین خبرهای شیراز</div>
      <div id="outro-sub">برای فوری‌ترین خبرهای ایران و شیراز فالو کنید</div>
      <div id="follow-pill">
        <div class="fp-half" dir="ltr">@ShirazLastNews</div>
        <div class="fp-div"></div>
        <div class="fp-half" id="fp-status">فالو کنید +</div>
        <div id="click-ripple"></div>
      </div>
    </div>
  </div>

  <div id="hud">
    <div id="prog-bars"></div>
    <div id="hud-row">
      <div id="brand-left">
        <img id="brand-logo" src="" style="display:none;" />
        <div id="brand-handle">@ShirazLastNews</div>
      </div>
      <div id="eq-bars">
        <div class="eq-b"></div><div class="eq-b"></div><div class="eq-b"></div><div class="eq-b"></div>
        <div class="eq-b"></div><div class="eq-b"></div><div class="eq-b"></div><div class="eq-b"></div>
      </div>
      <div id="counter-pill">۰۱ / ۰۴</div>
    </div>
    <div id="footer-label">بسته خبری سینمایی  |  مهم‌ترین اخبار ایران و شیراز</div>
  </div>

  <div id="whip-streak"></div>
  <div id="flash-overlay"></div>
  <div id="grain"></div>
</div>

<script>
const D = {data_json};
const stage = document.getElementById('stage');
const sceneWrap = document.getElementById('scene-wrap');
const bgLayer = document.getElementById('bg-layer');
const orb1 = document.getElementById('orb1');
const orb2 = document.getElementById('orb2');
const depthStage = document.getElementById('depth-stage');
const depthBgSharp = document.getElementById('depth-bg-sharp');
const depthText = document.getElementById('depth-backdrop-text');
const depthSubj = document.getElementById('depth-subject');
const card3dWrap = document.getElementById('card3d-wrap');
const card3dImg = document.getElementById('card3d-img');
const lowerGlass = document.getElementById('lower-glass');
const slideTag = document.getElementById('slide-tag');
const slideNum = document.getElementById('slide-num');
const hlWordsBox = document.getElementById('headline-words');
const coldOpen = document.getElementById('cold-open');
const coldMontageBox = document.getElementById('cold-montage-box');
const coldMontageImg = document.getElementById('cold-montage-img');
const coldCard = document.getElementById('cold-card');
const coldHook = document.getElementById('cold-hook-text');
const coldSub = document.getElementById('cold-sub');
const coldMeta = document.getElementById('cold-meta');
const outroLayer = document.getElementById('outro-layer');
const outroCard = document.getElementById('outro-card');
const outroQ = document.getElementById('outro-q-txt');
const followPill = document.getElementById('follow-pill');
const fpStatus = document.getElementById('fp-status');
const clickRipple = document.getElementById('click-ripple');
const hud = document.getElementById('hud');
const progBars = document.getElementById('prog-bars');
const counterPill = document.getElementById('counter-pill');
const eqBars = Array.from(document.querySelectorAll('.eq-b'));
const whipStreak = document.getElementById('whip-streak');
const flashOverlay = document.getElementById('flash-overlay');
const grain = document.getElementById('grain');
const sweepCard = document.getElementById('sweep-card');
const sweepLower = document.getElementById('sweep-lower');
const sweepCold = document.getElementById('sweep-cold');
const sweepOutro = document.getElementById('sweep-outro');

if (D.logo_uri) {{
  const lg = document.getElementById('brand-logo');
  lg.src = D.logo_uri;
  lg.style.display = 'block';
}}

progBars.innerHTML = '';
const pFills = [];
for (let i = 0; i < D.slides.length; i++) {{
  const tr = document.createElement('div');
  tr.className = 'pbar-track';
  const fl = document.createElement('div');
  fl.className = 'pbar-fill';
  tr.appendChild(fl);
  progBars.appendChild(tr);
  pFills.push(fl);
}}

coldHook.innerHTML = '';
(D.cold_open.words || []).forEach(w => {{
  const sp = document.createElement('span');
  sp.textContent = w.text;
  sp.className = w.hl ? 'w-tok w-hl' : 'w-tok';
  coldHook.appendChild(sp);
}});
coldSub.textContent = D.cold_open.sub;
coldMeta.textContent = D.date_str + '  •  @ShirazLastNews';
outroQ.textContent = D.outro_question;

function clamp(v, a, b) {{ return Math.max(a, Math.min(b, v)); }}
function easeOutCubic(x) {{ return 1 - Math.pow(1 - clamp(x, 0, 1), 3); }}
function easeOutBack(x) {{
  const c1 = 1.70158, c3 = c1 + 1, t = clamp(x, 0, 1);
  return 1 + c3 * Math.pow(t - 1, 3) + c1 * Math.pow(t - 1, 2);
}}

const timeline = [];
let acc = 0;
timeline.push({{ type: 'cold', start: acc, dur: D.durs[0] }});
acc += D.durs[0];
for (let i = 0; i < D.slides.length; i++) {{
  timeline.push({{ type: 'news', idx: i, start: acc, dur: D.durs[i + 1] }});
  acc += D.durs[i + 1];
}}
timeline.push({{ type: 'outro', start: acc, dur: D.durs[D.durs.length - 1] }});

let activeSlideIdx = -2;
let wordSpans = [];

function mountNewsSlide(idx) {{
  if (activeSlideIdx === idx) return;
  activeSlideIdx = idx;
  const sl = D.slides[idx];
  const isGold = (idx % 2 === 1);
  const accent = isGold ? '#f5c62e' : '#38dafa';
  const glow = isGold ? 'rgba(245,198,46,0.55)' : 'rgba(56,218,250,0.55)';
  stage.style.setProperty('--accent', accent);
  stage.style.setProperty('--accent-glow', glow);

  slideTag.textContent = sl.tag;
  slideNum.textContent = sl.num_fa;
  counterPill.textContent = sl.counter_fa;
  bgLayer.style.backgroundImage = sl.orig_uri ? `url('${{sl.orig_uri}}')` : 'none';

  if (sl.has_depth && sl.hero_uri && sl.fg_uri) {{
    depthStage.style.display = 'block';
    depthBgSharp.style.backgroundImage = `url('${{sl.hero_uri}}')`;
    depthText.textContent = sl.backdrop_word;
    depthSubj.style.backgroundImage = `url('${{sl.fg_uri}}')`;
    depthSubj.style.filter = `drop-shadow(0 0 22px ${{glow}})`;
    card3dWrap.style.display = 'none';
    lowerGlass.style.top = '1045px';
  }} else {{
    depthStage.style.display = 'none';
    card3dWrap.style.display = 'block';
    card3dImg.style.backgroundImage = sl.orig_uri ? `url('${{sl.orig_uri}}')` : 'none';
    lowerGlass.style.top = '1055px';
  }}

  hlWordsBox.innerHTML = '';
  wordSpans = [];
  const totalLen = sl.headline.length;
  hlWordsBox.style.fontSize = totalLen > 78 ? '38px' : (totalLen > 58 ? '42px' : '46px');
  sl.words.forEach(w => {{
    const sp = document.createElement('span');
    sp.textContent = w.text;
    sp.className = w.hl ? 'w-tok w-hl' : 'w-tok';
    hlWordsBox.appendChild(sp);
    wordSpans.push(sp);
  }});
}}

window.seekTo = function(t) {{
  const fIdx = Math.floor(t * 25);
  grain.style.transform = `translate3d(${{(fIdx * 17) % 40 - 20}}px, ${{(fIdx * 29) % 40 - 20}}px, 0)`;
  orb1.style.transform = `translate3d(${{(Math.sin(t * 0.7) * 55).toFixed(1)}}px, ${{(Math.cos(t * 0.5) * 45).toFixed(1)}}px, 0)`;
  orb2.style.transform = `translate3d(${{(Math.cos(t * 0.6) * 55).toFixed(1)}}px, ${{(Math.sin(t * 0.8) * 45).toFixed(1)}}px, 0)`;

  let seg = timeline[timeline.length - 1];
  for (let i = 0; i < timeline.length; i++) {{
    if (t >= timeline[i].start && t < timeline[i].start + timeline[i].dur) {{
      seg = timeline[i];
      break;
    }}
  }}
  const lt = Math.max(0, t - seg.start);
  const frac = clamp(lt / Math.max(0.1, seg.dur), 0, 1);

  whipStreak.style.opacity = '0';
  flashOverlay.style.opacity = '0';
  sceneWrap.style.filter = 'none';
  sceneWrap.style.transform = 'none';

  const lvl = (fIdx < D.pulses.length) ? D.pulses[fIdx] : (0.4 + 0.3 * Math.abs(Math.sin(t * 9)));
  const eqW = [0.45, 0.82, 1.0, 0.72, 0.94, 0.65, 0.85, 0.45];
  eqBars.forEach((b, bi) => {{
    const mod = 0.58 + 0.42 * Math.abs(Math.sin(t * 14 + bi * 0.9));
    b.style.height = Math.max(10, Math.round(48 * lvl * eqW[bi] * mod)) + 'px';
  }});

  if (seg.type === 'cold') {{
    coldOpen.style.display = 'block';
    outroLayer.style.display = 'none';
    hud.style.display = 'none';
    lowerGlass.style.display = 'none';
    card3dWrap.style.display = 'none';
    depthStage.style.display = 'none';

    const mPhotos = D.montage_uris || [];
    if (mPhotos.length > 0) {{
      coldMontageBox.style.display = 'block';
      const slot = Math.max(0.45, seg.dur / mPhotos.length);
      const mi = Math.min(mPhotos.length - 1, Math.floor(lt / slot));
      const slt = (lt - mi * slot) / Math.max(0.05, slot);
      bgLayer.style.backgroundImage = `url('${{mPhotos[mi]}}')`;
      bgLayer.style.transform = 'scale(1.04)';
      bgLayer.style.filter = 'blur(20px) brightness(0.40)';
      coldMontageImg.style.backgroundImage = `url('${{mPhotos[mi]}}')`;
      coldMontageImg.style.transform = `scale(${{(1.00 + 0.05 * slt).toFixed(4)}})`;
      if (slt < 0.14 && mi > 0) flashOverlay.style.opacity = (0.24 * (1 - slt / 0.14)).toFixed(3);
    }} else {{
      coldMontageBox.style.display = 'none';
    }}

    const pIn = easeOutBack(lt / 0.40);
    const sc = 0.88 + 0.12 * pIn;
    const rotX = (1 - easeOutCubic(lt / 0.42)) * 12;
    coldCard.style.transform = `perspective(1200px) scale(${{sc.toFixed(4)}}) rotateX(${{rotX.toFixed(2)}}deg)`;
    coldCard.style.opacity = clamp(lt / 0.16, 0, 1).toFixed(3);
    sweepCold.style.left = (-320 + 1500 * ((lt * 0.85) % 1)) + 'px';

    if (lt > seg.dur - 0.20) {{
      const wp = (lt - (seg.dur - 0.20)) / 0.20;
      sceneWrap.style.filter = `blur(${{(wp * 12).toFixed(1)}}px)`;
      whipStreak.style.opacity = Math.sin(wp * Math.PI).toFixed(3);
      whipStreak.style.left = (-200 + 1480 * wp) + 'px';
    }}
    return;
  }}

  if (seg.type === 'news') {{
    coldOpen.style.display = 'none';
    outroLayer.style.display = 'none';
    hud.style.display = 'block';
    lowerGlass.style.display = 'block';
    mountNewsSlide(seg.idx);
    const sl = D.slides[seg.idx];

    pFills.forEach((pf, pi) => {{
      if (pi < seg.idx) {{
        pf.style.width = '100%';
        pf.style.background = 'rgba(255,255,255,0.92)';
      }} else if (pi === seg.idx) {{
        pf.style.width = (frac * 100).toFixed(1) + '%';
        pf.style.background = (seg.idx % 2 === 1) ? '#f5c62e' : '#38dafa';
      }} else {{
        pf.style.width = '0%';
      }}
    }});

    bgLayer.style.transform = `scale(${{(1.02 + 0.04 * frac).toFixed(4)}})`;
    bgLayer.style.filter = 'blur(22px) brightness(0.42) saturate(1.22)';

    if (sl.has_depth && sl.hero_uri && sl.fg_uri) {{
      depthBgSharp.style.transform = `translate3d(${{(-10 * frac).toFixed(1)}}px, 0, 0) scale(${{(1.00 + 0.04 * frac).toFixed(4)}})`;
      const txtY = 38 * (1 - easeOutCubic(lt / 0.42));
      depthText.style.transform = `translate3d(0, ${{txtY.toFixed(1)}}px, 0) scale(${{(0.95 + 0.06 * frac).toFixed(4)}})`;
      depthText.style.opacity = clamp(lt / 0.22, 0, 1).toFixed(3);
      const fgY = 18 * (1 - easeOutCubic(lt / 0.36));
      depthSubj.style.transform = `translate3d(${{(12 * frac).toFixed(1)}}px, ${{fgY.toFixed(1)}}px, 0) scale(${{(1.01 + 0.06 * frac).toFixed(4)}})`;
    }} else {{
      const cardIn = easeOutCubic(lt / 0.40);
      const rotY = Math.sin(t * 1.1 + seg.idx) * 4.2;
      const rotX = Math.cos(t * 0.9) * 2.0 + (1 - cardIn) * 12;
      const cy = (1 - cardIn) * 56 + Math.sin(t * 1.5) * 6;
      card3dWrap.style.transform = `translate3d(0, ${{cy.toFixed(1)}}px, 0) rotateY(${{rotY.toFixed(2)}}deg) rotateX(${{rotX.toFixed(2)}}deg)`;
      card3dImg.style.transform = `scale(${{(1.00 + 0.04 * frac).toFixed(4)}})`;
      sweepCard.style.left = (-300 + 1450 * ((lt * 0.55) % 1)) + 'px';
    }}

    const glIn = easeOutCubic(lt / 0.32);
    lowerGlass.style.transform = `translate3d(0, ${{(38 * (1 - glIn)).toFixed(1)}}px, 0)`;
    lowerGlass.style.opacity = clamp(lt / 0.16, 0, 1).toFixed(3);
    sweepLower.style.left = (-300 + 1500 * (((lt + 0.35) * 0.48) % 1)) + 'px';

    const spStart = sl.speech_start || 0.15;
    const spDur = Math.max(0.8, sl.speech_dur || (seg.dur - 0.35));
    const nW = wordSpans.length;
    wordSpans.forEach((sp, wi) => {{
      const wt = spStart + (wi / Math.max(1, nW)) * (spDur * 0.86);
      const wp = clamp((lt - wt) / 0.16, 0, 1);
      const scW = 0.82 + 0.18 * easeOutBack(wp);
      sp.style.opacity = wp.toFixed(3);
      sp.style.transform = `scale(${{scW.toFixed(3)}}) translateY(${{(8 * (1 - wp)).toFixed(1)}}px)`;
      const isNow = (lt >= wt && lt < wt + (spDur / Math.max(1, nW)) * 1.25);
      if (isNow) sp.classList.add('w-active');
      else sp.classList.remove('w-active');
    }});

    if (lt < 0.18) {{
      const wp = 1 - lt / 0.18;
      sceneWrap.style.filter = `blur(${{(wp * 10).toFixed(1)}}px)`;
      sceneWrap.style.transform = `translateX(${{(-wp * 65).toFixed(1)}}px)`;
      whipStreak.style.opacity = (wp * 0.80).toFixed(3);
      whipStreak.style.left = (1280 - 1480 * (lt / 0.18)) + 'px';
    }} else if (lt > seg.dur - 0.18) {{
      const wp = (lt - (seg.dur - 0.18)) / 0.18;
      sceneWrap.style.filter = `blur(${{(wp * 10).toFixed(1)}}px)`;
      sceneWrap.style.transform = `translateX(${{(wp * 65).toFixed(1)}}px)`;
      whipStreak.style.opacity = (wp * 0.85).toFixed(3);
      whipStreak.style.left = (-200 + 1480 * wp) + 'px';
    }}
    return;
  }}

  coldOpen.style.display = 'none';
  outroLayer.style.display = 'block';
  hud.style.display = 'none';
  lowerGlass.style.display = 'none';
  card3dWrap.style.display = 'none';
  depthStage.style.display = 'none';
  bgLayer.style.backgroundImage = 'none';

  const oIn = easeOutBack(lt / 0.36);
  outroCard.style.transform = `scale(${{(0.90 + 0.10 * oIn).toFixed(4)}})`;
  sweepOutro.style.left = (-300 + 1480 * ((lt * 0.65) % 1)) + 'px';

  const clickT = seg.dur * 0.48;
  const cdt = lt - clickT;
  if (cdt >= 0) {{
    followPill.classList.add('followed');
    fpStatus.textContent = '✓ دنبال شد';
    const press = (cdt < 0.12) ? (1 - 0.05 * Math.sin((cdt / 0.12) * Math.PI)) : 1.0;
    followPill.style.transform = `scale(${{press.toFixed(3)}})`;
    if (cdt < 0.55) {{
      const rp = cdt / 0.55;
      clickRipple.style.opacity = (1 - rp).toFixed(3);
      clickRipple.style.transform = `translate(-50%,-50%) scale(${{(0.4 + 6.5 * rp).toFixed(2)}})`;
    }} else {{
      clickRipple.style.opacity = '0';
    }}
  }} else {{
    followPill.classList.remove('followed');
    fpStatus.textContent = 'فالو کنید +';
    followPill.style.transform = 'scale(1)';
    clickRipple.style.opacity = '0';
  }}
}};

window.seekTo(0);
</script>
</body>
</html>"""


async def render_cinema_reel_playwright(items: list, editorial: dict, narration: dict, work_dir: str, helpers: dict) -> tuple:
    from playwright.async_api import async_playwright

    to_fa = helpers["to_fa"]
    find_logo = helpers["find_logo"]
    get_now = helpers["get_now"]
    j_months = helpers["j_months"]
    j_days = helpers["j_days"]
    tmp_root = helpers["tmp_root"]

    ed_items = editorial.get("items") or []
    n_news = len(ed_items)

    depth_assets = []
    montage_uris = []
    for idx, it in enumerate(items[:n_news]):
        res = await asyncio.to_thread(extract_subject_cutout_sync, it.get("photo", ""), work_dir, idx)
        orig_uri = Path(res["orig_path"]).resolve().as_uri() if res["orig_path"] else ""
        hero_uri = Path(res["hero_path"]).resolve().as_uri() if res["hero_path"] else ""
        fg_uri = Path(res["fg_path"]).resolve().as_uri() if res["fg_path"] else ""
        if orig_uri:
            montage_uris.append(orig_uri)
        depth_assets.append({
            "orig_uri": orig_uri,
            "hero_uri": hero_uri,
            "fg_uri": fg_uri,
            "has_depth": res["has_depth"],
        })

    jnow = jdatetime.datetime.fromgregorian(datetime=get_now())
    date_str = to_fa(f"{j_days[jnow.weekday()]} {jnow.day} {j_months[jnow.month]} {jnow.year}")
    logo_p = find_logo()
    logo_uri = Path(logo_p).resolve().as_uri() if (logo_p and os.path.exists(logo_p)) else ""

    cold_kws = set(editorial.get("cold_open_keywords") or [])
    cold_words = [
        {"text": w, "hl": w.strip("«»\"'،؛:!.؟?()-—/") in cold_kws}
        for w in (editorial.get("cold_open_visual") or "").split()
    ]
    sub_cnt = max(1, n_news - 1)
    cold_sub = f"و {to_fa(str(sub_cnt))} خبر مهم دیگر در {to_fa(str(int(round(sum(narration['durs'])))))} ثانیه" if n_news > 1 else "فوری‌ترین خبر امروز ایران و شیراز"

    slides_payload = []
    spans = narration.get("speech_spans") or []
    for idx, ed in enumerate(ed_items):
        kw_set = set(ed.get("keywords") or [])
        words_arr = [
            {"text": w, "hl": w.strip("«»\"'،؛:!.؟?()-—/") in kw_set}
            for w in (ed.get("display_headline") or "").split()
        ]
        sp_st, sp_du = spans[idx + 1] if (idx + 1) < len(spans) else (0.15, 3.0)
        da = depth_assets[idx] if idx < len(depth_assets) else {"orig_uri": "", "hero_uri": "", "fg_uri": "", "has_depth": False}
        slides_payload.append({
            "headline": ed.get("display_headline", ""),
            "words": words_arr,
            "tag": ed.get("tag", "خبر ایران"),
            "backdrop_word": ed.get("backdrop_word", ed.get("tag", "فوری")),
            "num_fa": to_fa(f"خبر {idx + 1:02d}"),
            "counter_fa": to_fa(f"{idx + 1:02d} / {n_news:02d}"),
            "orig_uri": da["orig_uri"],
            "hero_uri": da["hero_uri"],
            "fg_uri": da["fg_uri"],
            "has_depth": da["has_depth"],
            "speech_start": sp_st,
            "speech_dur": sp_du,
        })

    scene_data = {
        "date_str": date_str,
        "logo_uri": logo_uri,
        "montage_uris": montage_uris[:4],
        "cold_open": {"words": cold_words, "sub": cold_sub},
        "outro_question": editorial.get("outro_question", "کدوم خبر امروز مهم‌تر بود؟ شماره‌شو کامنت کن!"),
        "slides": slides_payload,
        "durs": narration["durs"],
        "pulses": narration.get("pulses") or [],
    }

    font_uris = {
        "bold": _font_uri(["fonts/Vazirmatn-Bold.ttf", "/usr/share/fonts/truetype/vazirmatn/Vazirmatn-Bold.ttf"]),
        "regular": _font_uri(["fonts/Vazirmatn-Regular.ttf", "/usr/share/fonts/truetype/vazirmatn/Vazirmatn-Regular.ttf"]),
        "display": _font_uri(["fonts/Lalezar-Regular.ttf", "fonts/Vazirmatn-Bold.ttf"]),
    }

    html_path = os.path.join(work_dir, "cinema_scene.html")
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(_build_cinema_html(scene_data, font_uris))

    fps = 25
    total_sec = sum(narration["durs"])
    # ۰.۲۰ ثانیه حاشیه امن ویدئویی در پایان تا آخرین کلمه هرگز توسط -shortest بریده نشود
    total_frames = max(25, int(math.ceil((total_sec + 0.20) * fps)))
    out_mp4 = os.path.join(tmp_root, f"cinema3d_{int(time.time() * 1000)}.mp4")

    ff_cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-f", "image2pipe", "-vcodec", "mjpeg", "-r", str(fps), "-i", "-",
        "-i", narration["audio_path"],
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "160k", "-shortest", "-movflags", "+faststart",
        out_mp4,
    ]
    ff_proc = await asyncio.create_subprocess_exec(
        *ff_cmd,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )

    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=True,
                args=[
                    "--no-sandbox",
                    "--disable-setuid-sandbox",
                    "--disable-dev-shm-usage",
                    "--font-render-hinting=none",
                ],
            )
            context = await browser.new_context(viewport={"width": 1080, "height": 1920}, device_scale_factor=1)
            page = await context.new_page()
            await page.goto(Path(html_path).resolve().as_uri(), wait_until="load")
            await page.evaluate("() => document.fonts.ready")
            cdp = await context.new_cdp_session(page)

            for fi in range(total_frames):
                t_sec = fi / fps
                await page.evaluate("(t) => window.seekTo(t)", t_sec)
                shot = await cdp.send("Page.captureScreenshot", {"format": "jpeg", "quality": 92})
                jpg_bytes = base64.b64decode(shot["data"])
                if ff_proc.stdin:
                    ff_proc.stdin.write(jpg_bytes)
                    if fi % 10 == 0:
                        await ff_proc.stdin.drain()

            await browser.close()

        if ff_proc.stdin:
            try:
                ff_proc.stdin.close()
                await ff_proc.stdin.wait_closed()
            except Exception:
                pass
        _, stderr_data = await ff_proc.communicate()
        if ff_proc.returncode != 0:
            raise RuntimeError(f"Cinema FFmpeg error: {stderr_data.decode('utf-8', errors='ignore')[-300:]}")
    except Exception:
        try:
            ff_proc.kill()
        except Exception:
            pass
        raise

    depth_cnt = sum(1 for d in depth_assets if d["has_depth"])
    return out_mp4, depth_cnt


async def build_luxury_cinema_reel(session, items: list, work_dir: str, helpers: dict) -> tuple:
    """نقطه ورود یکپارچه ترکیب ۱ + ۲ + ۳ (کادر کامل بدون زوم + 2.5D + سناریوی کامل + صدای چندلایه)."""
    editorial = await prepare_cinema_editorial(session, items, helpers)
    narration = await prepare_cinema_audio(session, editorial, work_dir, helpers)
    mp4_path, depth_cnt = await render_cinema_reel_playwright(items, editorial, narration, work_dir, helpers)
    return mp4_path, narration, editorial, depth_cnt
    
