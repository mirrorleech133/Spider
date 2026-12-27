import os
import re
import json
import time
import asyncio
import subprocess
import requests
import shutil
import pytz
import uuid
import aiohttp
from datetime import datetime
from urllib.parse import urljoin
from concurrent.futures import ThreadPoolExecutor
from pyrogram.enums import ParseMode
from pyrogram import Client, filters
from pyrogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery
from pyrogram.errors import FloodWait
import pyromod.listen
import cloudscraper
from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad
from Extractor import app
from config import PREMIUM_LOGS, BOT_TEXT
from Extractor.core.utils import forward_to_log

# ============ CONFIG ============
API_URL = "https://api.classplusapp.com"
scraper = cloudscraper.create_scraper()
s = scraper
s.session_data = {}

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WASM_PATH = os.path.join(BASE_DIR, "obfuscator_bg.wasm")
NODE_SCRIPT = os.path.join(BASE_DIR, "wasm_run.js")
WASM_URL = "https://web.classplusapp.com/obfuscator_bg.wasm"
TEMP_DIR = os.path.join(BASE_DIR, "_temp_dl")
os.makedirs(TEMP_DIR, exist_ok=True)

# ============ CONTROL FLAGS ============
STOP_FLAG = False
SKIP_FLAG = False
CURRENT_STATS = {"idx": 0, "total": 0, "ok": 0, "fail": 0, "name": ""}

# ============ WASM JS ============
WASM_JS = r"""const fs = require('fs');
const wasmPath = process.argv[2];
const signedUrl = process.argv[3];
const bytes = fs.readFileSync(wasmPath);
const enc = new TextEncoder(), dec = new TextDecoder('utf-8');
let X = null;
const impl = {
    __wbindgen_malloc: (size, align) => X.__wbindgen_malloc(size, align || 1),
    __wbindgen_realloc: (ptr, old, align, nw) => X.__wbindgen_realloc(ptr, old, align, nw),
    __wbindgen_free: () => {},
    __wbindgen_string_new: (ptr, len) => dec.decode(new Uint8Array(X.memory.buffer, ptr >>> 0, len)),
    __wbindgen_string_get: (retptr, val) => {
        const b = enc.encode(typeof val === 'string' ? val : '');
        const ptr = X.__wbindgen_malloc(b.length, 1);
        new Uint8Array(X.memory.buffer).set(b, ptr >>> 0);
        const i32 = new Int32Array(X.memory.buffer);
        i32[(retptr >>> 2)] = ptr >>> 0;
        i32[(retptr >>> 2) + 1] = b.length;
    },
    __wbindgen_exn_store: () => {},
    __wbindgen_throw: (ptr, len) => { throw new Error(dec.decode(new Uint8Array(X.memory.buffer, ptr >>> 0, len))); },
    __externref_table_alloc: () => X.__externref_table_alloc(),
    __externref_table_dealloc: (i) => X.__externref_table_dealloc(i),
    __wbindgen_start: () => {},
};
const wbg = new Proxy(impl, { get: (t, name) => (name in t) ? t[name] : ((...a) => 0) });
(async () => {
    try {
        const { instance } = await WebAssembly.instantiate(bytes, { wbg });
        X = instance.exports;
        if (X.__wbindgen_start) X.__wbindgen_start();
        if (X.init_wasm) { try { X.init_wasm(); } catch (e) {} }
        for (let i = 0; i < 60; i++) {
            try { if (X.is_initialized && X.is_initialized()) break; } catch (e) {}
            await new Promise(r => setTimeout(r, 50));
        }
        const result = X.deobfuscate(signedUrl, null);
        console.log(typeof result === 'string' ? result : JSON.stringify(result));
    } catch (e) {
        console.error(JSON.stringify({ error: e.message }));
        process.exit(1);
    }
})();
"""

# ============ HELPERS ============
def setup_wasm():
    if not os.path.exists(NODE_SCRIPT):
        with open(NODE_SCRIPT, "w", encoding="utf-8") as f:
            f.write(WASM_JS)
    if not os.path.exists(WASM_PATH):
        try:
            r = requests.get(WASM_URL, timeout=60)
            if r.status_code == 200:
                with open(WASM_PATH, "wb") as f:
                    f.write(r.content)
                return True
        except:
            pass
    return os.path.exists(WASM_PATH)

setup_wasm()

def now():
    return datetime.now(pytz.timezone('Asia/Kolkata')).strftime("%d-%m-%Y %I:%M %p")

def clean_name(n):
    return re.sub(r'[<>:"/\\|?*]', '', n).strip()[:100]

# ============ VIDEO HELPERS ============
def get_video_info(path):
    try:
        cmd = ["ffprobe", "-v", "error", "-select_streams", "v:0",
               "-show_entries", "stream=width,height,duration",
               "-show_entries", "format=duration", "-of", "json", path]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        data = json.loads(res.stdout)
        s = data.get("streams", [{}])[0]
        fmt = data.get("format", {})
        duration = float(s.get("duration") or fmt.get("duration") or 0)
        width = int(s.get("width", 1280))
        height = int(s.get("height", 720))
        return duration, width, height
    except:
        return 0, 1280, 720

def generate_thumbnail(video_path, thumb_path):
    try:
        dur, _, _ = get_video_info(video_path)
        ss = max(2, int(dur / 2))
        cmd = ["ffmpeg", "-y", "-ss", str(ss), "-i", video_path,
               "-vframes", "1", "-q:v", "2", thumb_path]
        subprocess.run(cmd, capture_output=True, timeout=15)
        if os.path.exists(thumb_path) and os.path.getsize(thumb_path) > 1000:
            return thumb_path
    except:
        pass
    return None

# ============ WASM KEY WITH CACHE ============
WASM_KEY_CACHE = {}

def get_key_iv_cached(signed_url):
    base_url = signed_url.rsplit('/', 1)[0]
    if base_url in WASM_KEY_CACHE:
        return WASM_KEY_CACHE[base_url]
    try:
        res = subprocess.run(["node", NODE_SCRIPT, WASM_PATH, signed_url],
                             capture_output=True, text=True, timeout=30)
        if res.returncode == 0:
            d = json.loads(res.stdout.strip())
            key = bytes.fromhex(d["key"])
            iv = bytes.fromhex(d.get("iv", "0" * 32))
            WASM_KEY_CACHE[base_url] = (key, iv)
            return key, iv
    except:
        pass
    return None, None

def get_signed_url(token, content_hash):
    try:
        r = requests.get(f"{API_URL}/cams/uploader/video/jw-signed-url",
                         params={"contentId": content_hash},
                         headers={"x-access-token": token}, timeout=15)
        if r.status_code == 200:
            d = r.json()
            return d.get("data", {}).get("url") or d.get("url")
    except:
        pass
    return None

# ============ DOWNLOAD FUNCTIONS ============
def download_pdf(url, path):
    try:
        r = requests.get(url, stream=True, timeout=60)
        if r.status_code == 200:
            with open(path, "wb") as f:
                for chunk in r.iter_content(chunk_size=8192):
                    if chunk:
                        f.write(chunk)
            return os.path.exists(path) and os.path.getsize(path) > 1000
    except:
        pass
    return False

async def download_encrypted_video_fast(signed_url, key, iv, token, mp4_path):
    headers = {"x-access-token": token}
    async with aiohttp.ClientSession(headers=headers) as session:
        try:
            async with session.get(signed_url, timeout=15) as r:
                if r.status != 200:
                    return False
                lines = (await r.text()).split('\n')
            
            variant_url = None
            base = signed_url.rsplit('/', 1)[0] + '/'
            for i, line in enumerate(lines):
                if "#EXT-X-STREAM-INF" in line and i + 1 < len(lines):
                    variant_url = urljoin(base, lines[i + 1].strip())
                    break
            if not variant_url:
                return False
            
            async with session.get(variant_url, timeout=15) as r2:
                vbase = variant_url.rsplit('/', 1)[0] + '/'
                segs = [urljoin(vbase, l.strip()) for l in (await r2.text()).split('\n')
                        if l.strip().endswith('.ts') and not l.startswith('#')]
            if not segs:
                return False
            
            print(f"  [*] Downloading {len(segs)} segments in parallel...")
            ts_path = mp4_path.replace('.mp4', '_t.ts')
            semaphore = asyncio.Semaphore(20)
            
            async def fetch_and_decrypt(seg_url):
                async with semaphore:
                    for _ in range(3):
                        try:
                            async with session.get(seg_url, timeout=30) as resp:
                                if resp.status == 200:
                                    data = await resp.read()
                                    if key:
                                        dec = AES.new(key, AES.MODE_CBC, iv).decrypt(data)
                                        if dec[:1] != b'\x47':
                                            try:
                                                dec = unpad(dec, 16)
                                            except:
                                                pass
                                        return dec
                                    return data
                        except:
                            await asyncio.sleep(1)
                    return b""

            tasks = [fetch_and_decrypt(s) for s in segs]
            results = await asyncio.gather(*tasks)
            
            with open(ts_path, "wb") as f:
                for chunk in results:
                    if chunk:
                        f.write(chunk)
            
            cmd = ["ffmpeg", "-y", "-i", ts_path, "-c", "copy",
                   "-bsf:a", "aac_adtstoasc", "-movflags", "+faststart", mp4_path]
            subprocess.run(cmd, capture_output=True)
            if os.path.exists(ts_path):
                os.remove(ts_path)
            return os.path.exists(mp4_path) and os.path.getsize(mp4_path) > 1024
        except Exception as e:
            print(f"  [!] Error: {e}")
            return False

def download_plain_video(url, token, mp4_path):
    headers_str = (f"x-access-token: {token}\r\n"
                   "Origin: https://web.classplusapp.com\r\n"
                   "Referer: https://web.classplusapp.com/\r\n"
                   "User-Agent: Mozilla/5.0")
    cmd = ["ffmpeg", "-y", "-headers", headers_str, "-i", url,
           "-c", "copy", "-bsf:a", "aac_adtstoasc", "-movflags", "+faststart", mp4_path]
    subprocess.run(cmd, capture_output=True)
    return os.path.exists(mp4_path) and os.path.getsize(mp4_path) > 1024

# ============ WELCOME ============
WELCOME_TEXT = (
    "👋 <b>Welcome to {bot_name}!</b>\n\n"
    "🎓 <b>Classplus Course Extractor & Downloader</b>\n\n"
    "━━━━━━━━━━━━━━━━━━━━\n"
    "📌 <b>COMMANDS</b>\n"
    "━━━━━━━━━━━━━━━━━━━━\n\n"
    "🔹 <code>/cp</code> - Extract course\n"
    "🔹 <code>/dl</code> - Download from .txt\n"
    "🔹 <code>/stop</code> - Stop download 🛑\n"
    "🔹 <code>/skip</code> - Skip current file ⏭️\n"
    "🔹 <code>/stats</code> - Current progress 📊\n"
    "🔹 <code>/help</code> - Help guide\n"
    "🔹 <code>/status</code> - Bot status\n\n"
    "━━━━━━━━━━━━━━━━━━━━\n"
    "⚡ <b>Features:</b>\n"
    "• 20x Parallel Downloads\n"
    "• Auto WASM Decryption\n"
    "• HD 720p + Thumbnail\n"
    "• Smart Upload (Fast)\n"
    "━━━━━━━━━━━━━━━━━━━━\n\n"
    "🚀 <b>Click a button below!</b>"
)

@app.on_message(filters.command("start"))
async def start_cmd(client, message: Message):
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("📥 Extract", callback_data="cmd_cp"),
         InlineKeyboardButton("⬇️ Download", callback_data="cmd_dl")],
        [InlineKeyboardButton("❓ Help", callback_data="cmd_help"),
         InlineKeyboardButton("📊 Status", callback_data="cmd_status")],
        [InlineKeyboardButton("👨‍💻 Developer", url="https://t.me/piyushh_rm")]
    ])
    await message.reply_photo(
        photo="https://envs.sh/PQ_.jpg",
        caption=WELCOME_TEXT.format(bot_name=BOT_TEXT or "Classplus Bot"),
        reply_markup=keyboard,
        parse_mode=ParseMode.HTML
    )

@app.on_callback_query()
async def callback_handler(client, query: CallbackQuery):
    data = query.data
    if data == "cmd_cp":
        await query.message.edit_text("📥 <b>Send /cp to extract course</b>", parse_mode=ParseMode.HTML)
    elif data == "cmd_dl":
        await query.message.edit_text("⬇️ <b>Send /dl to download</b>", parse_mode=ParseMode.HTML)
    elif data == "cmd_help":
        await query.message.edit_text(
            "❓ <b>HELP</b>\n\n"
            "<code>/cp</code> - Extract course\n"
            "<code>/dl</code> - Download videos/PDFs\n"
            "<code>/stop</code> - Stop download\n"
            "<code>/skip</code> - Skip current file\n"
            "<code>/stats</code> - Show progress\n"
            "<code>/help</code> - This menu\n"
            "<code>/status</code> - Bot status",
            parse_mode=ParseMode.HTML
        )
    elif data == "cmd_status":
        await query.message.edit_text(
            f"✅ <b>Bot Online</b>\n\n"
            f"🕐 {now()}\n"
            f"📂 Temp: {TEMP_DIR}\n"
            f"🔐 WASM: {'✅' if os.path.exists(WASM_PATH) else '❌'}\n"
            f"⏳ Active: {'YES' if CURRENT_STATS['total'] > 0 else 'NO'}",
            parse_mode=ParseMode.HTML
        )

@app.on_message(filters.command("help"))
async def help_cmd(client, message: Message):
    await message.reply_text(
        "❓ <b>HELP</b>\n\n"
        "<code>/cp</code> - Extract course\n"
        "<code>/dl</code> - Download from .txt\n"
        "<code>/stop</code> - Stop download 🛑\n"
        "<code>/skip</code> - Skip current ⏭️\n"
        "<code>/stats</code> - Progress 📊\n"
        "<code>/status</code> - Bot status",
        parse_mode=ParseMode.HTML
    )

@app.on_message(filters.command("status"))
async def status_cmd(client, message: Message):
    await message.reply_text(
        f"✅ <b>Bot Online</b>\n🕐 {now()}\n"
        f"⚡ 20x Parallel Mode",
        parse_mode=ParseMode.HTML
    )

# ============ CONTROL COMMANDS ============
@app.on_message(filters.command("stop"))
async def stop_cmd(client, message: Message):
    global STOP_FLAG
    STOP_FLAG = True
    await message.reply_text("🛑 <b>Download will stop after current file!</b>")

@app.on_message(filters.command("skip"))
async def skip_cmd(client, message: Message):
    global SKIP_FLAG
    SKIP_FLAG = True
    await message.reply_text("⏭️ <b>Current file will be skipped!</b>")

@app.on_message(filters.command("stats"))
async def stats_cmd(client, message: Message):
    stats = CURRENT_STATS
    if stats["total"] == 0:
        await message.reply_text("📊 <b>No active download</b>")
        return
    remaining = stats["total"] - stats["idx"]
    await message.reply_text(
        f"📊 <b>Download Stats</b>\n\n"
        f"🔄 Processing: [{stats['idx']}/{stats['total']}]\n"
        f"📄 Current: {stats['name'][:40]}\n\n"
        f"✅ Success: {stats['ok']}\n"
        f"❌ Failed: {stats['fail']}\n"
        f"⏳ Remaining: {remaining}",
        parse_mode=ParseMode.HTML
    )

# ============ EXTRACTOR (/cp) ============
@app.on_message(filters.command("cp"))
async def cp_cmd(client, message: Message):
    await message.reply_text(
        "🔹 <b>CLASSPLUS EXTRACTOR</b> 🔹\n\n"
        "Send login details:\n"
        "• <b>Mobile:</b> <code>ORG_CODE*MOBILE</code>\n"
        "• <b>Token:</b> paste token directly\n\n"
        "Example: <code>mvxiz*9876543210</code>",
        parse_mode=ParseMode.HTML
    )
    details = await client.ask(message.chat.id, "⏳ Waiting for login details...", timeout=300)
    await forward_to_log(details, "Classplus Extractor")
    user_input = details.text.strip()
    token = None
    org_name = "Classplus"

    if "*" in user_input:
        try:
            org_code, mobile = user_input.split("*", 1)
            org_code = org_code.strip()
            mobile = mobile.strip()
            dev_id = str(uuid.uuid4()).replace('-', '')
            h = {"Accept": "application/json, text/plain, */*", "region": "IN",
                 "accept-language": "en", "Content-Type": "application/json;charset=utf-8",
                 "Api-Version": "51", "device-id": dev_id}
            status_msg = await message.reply_text(f"🔍 Fetching org: <code>{org_code}</code>...")
            org_r = scraper.get(f"{API_URL}/v2/orgs/{org_code}", headers=h)
            if org_r.status_code != 200:
                await status_msg.edit_text("❌ Invalid org code!")
                return
            org_d = org_r.json().get("data", {})
            org_id = org_d.get("orgId")
            org_name = org_d.get("orgName", org_code)
            if not org_id:
                await status_msg.edit_text("❌ Org not found!")
                return
            await status_msg.edit_text(f"✅ Org: <b>{org_name}</b>\n📱 Sending OTP to +91 {mobile}...")
            otp_r = scraper.post(f"{API_URL}/v2/otp/generate", json={
                'countryExt': '91', 'orgCode': org_name, 'viaSms': '1',
                'mobile': mobile, 'orgId': org_id, 'otpCount': 0
            }, headers=h)
            if otp_r.status_code != 200:
                await status_msg.edit_text("❌ OTP send failed!")
                return
            otp_msg = await client.ask(message.chat.id, "📱 Enter OTP received:", timeout=300)
            otp = otp_msg.text.strip()
            if not otp.isdigit():
                await message.reply_text("❌ Invalid OTP!")
                return
            await status_msg.edit_text("🔐 Verifying OTP...")
            fp = str(uuid.uuid4()).replace('-', '')
            v_r = scraper.post(f"{API_URL}/v2/users/verify", json={
                "otp": otp, "countryExt": "91", "sessionId": otp_r.json()['data']['sessionId'],
                "orgId": org_id, "fingerprintId": fp, "mobile": mobile
            }, headers=h)
            if v_r.status_code == 200 and v_r.json().get('status') == 'success':
                token = v_r.json()['data']['token']
            elif v_r.status_code in [201, 409]:
                reg_r = scraper.post(f"{API_URL}/v2/users/register", json={
                    "contact": {"email": f"{uuid.uuid4().hex[:8]}@gmail.com", "countryExt": "91", "mobile": mobile},
                    "fingerprintId": fp, "name": "User", "orgId": org_id, "orgName": org_name,
                    "otp": otp, "sessionId": otp_r.json()['data']['sessionId'],
                    "type": 1, "viaEmail": 0, "viaSms": 1
                }, headers=h)
                if reg_r.status_code == 200:
                    token = reg_r.json().get('data', {}).get('token')
            if not token:
                await status_msg.edit_text("❌ Login failed!")
                return
            await status_msg.edit_text("✅ <b>Login Successful!</b>")
            await message.reply_text(f"🔑 Token:\n<code>{token}</code>", parse_mode=ParseMode.HTML)
            if PREMIUM_LOGS:
                await client.send_message(PREMIUM_LOGS, f"✅ New Login\nOrg: {org_name}\n<code>{token}</code>")
        except Exception as e:
            await message.reply_text(f"❌ Error: {str(e)[:200]}")
            return
    elif len(user_input) > 20:
        token = user_input
        if PREMIUM_LOGS:
            await client.send_message(PREMIUM_LOGS, f"🔑 Token Login\n<code>{token[:50]}...</code>")
    else:
        await message.reply_text("❌ Invalid input!")
        return

    await message.reply_text("📚 Fetching your courses...")
    h = {'x-access-token': token, 'user-agent': 'Mobile-Android',
         'app-version': '1.4.65.3', 'api-version': '29', 'device-id': '39F093FF35F201D9'}
    r = scraper.get(f"{API_URL}/v2/courses?tabCategoryId=1", headers=h)
    if r.status_code != 200:
        await message.reply_text("❌ Failed to fetch courses!")
        return
    courses = r.json().get("data", {}).get("courses", [])
    if not courses:
        await message.reply_text("❌ No courses found!")
        return
    text = "📚 <b>Your Courses</b>\n\n"
    for i, c in enumerate(courses, 1):
        text += f"{i}. <code>{c.get('name', 'Unknown')}</code>\n"
    text += f"\nTotal: {len(courses)} courses"
    await message.reply_text(text, parse_mode=ParseMode.HTML)
    sel = await client.ask(message.chat.id, "👆 Send course number:", timeout=180)
    if not sel.text.strip().isdigit():
        await message.reply_text("❌ Invalid!")
        return
    idx = int(sel.text.strip()) - 1
    if idx < 0 or idx >= len(courses):
        await message.reply_text("❌ Invalid number!")
        return
    course = courses[idx]
    course_id = course['id']
    course_name = course.get('name', 'Unknown')
    await message.reply_text(f"🔄 Extracting: <b>{course_name}</b>\n⏳ Please wait...")
    try:
        items = await crawl_course(h, course_id)
        txt_content = format_items(items)
        safe_name = clean_name(course_name)
        txt_path = os.path.join(TEMP_DIR, f"{safe_name}.txt")
        with open(txt_path, "w", encoding="utf-8") as f:
            f.write(txt_content)
        vid_count = sum(1 for i in items if i['type'] == 'video')
        pdf_count = sum(1 for i in items if i['type'] == 'pdf')
        caption = (f"🎓 <b>COURSE EXTRACTED</b>\n\n"
                   f"📱 App: {org_name}\n📚 Batch: {course_name}\n📅 Date: {now()}\n\n"
                   f"📊 Stats:\n├─ Total: {len(items)}\n├─ Videos: {vid_count}\n└─ PDFs: {pdf_count}\n\n"
                   f"🚀 By: @{(await client.get_me()).username}")
        await client.send_document(message.chat.id, txt_path, caption=caption)
        if PREMIUM_LOGS:
            await client.send_document(PREMIUM_LOGS, txt_path, caption=caption)
        os.remove(txt_path)
        await message.reply_text(f"✅ Extracted {len(items)} items!\n📥 Send <code>/dl</code> to download videos.", parse_mode=ParseMode.HTML)
    except Exception as e:
        await message.reply_text(f"❌ Error: {str(e)[:200]}")

async def crawl_course(headers, course_id, folder_id=0, path=""):
    items = []
    try:
        r = scraper.get(f"{API_URL}/v2/course/content/get",
                        params={"courseId": course_id, "folderId": folder_id},
                        headers=headers, timeout=10)
        data = r.json().get("data", {}).get("courseContent", [])
        for item in data:
            ct = str(item.get("contentType"))
            name = item.get("name", "Untitled")
            url = item.get("url", "")
            ch = item.get("contentHashId", "")
            cur_path = f"{path}/{name}" if path else name
            if ct == "1":
                sub = await crawl_course(headers, course_id, item.get("id"), cur_path)
                items.extend(sub)
            elif ct in ("2", "3") and url:
                icon = "🎬" if not url.lower().endswith('.pdf') else "📄"
                typ = "video" if icon == "🎬" else "pdf"
                items.append({"path": cur_path, "name": name, "url": url,
                              "type": typ, "icon": icon, "hash": ch})
    except:
        pass
    return items

def format_items(items):
    lines = []
    for i, it in enumerate(items, 1):
        hash_part = f"#HASH={it['hash']}" if it['hash'] and it['type'] == 'video' else ""
        lines.append(f"{it['icon']} {it['name']}: {it['url']}{hash_part}")
    return "\n".join(lines)

# ============ DOWNLOADER (/dl) - OPTIMIZED UPLOAD ============
@app.on_message(filters.command("dl"))
async def dl_cmd(client, message: Message):
    global STOP_FLAG, SKIP_FLAG
    
    # Reset flags
    STOP_FLAG = False
    SKIP_FLAG = False
    
    if not setup_wasm():
        await message.reply_text("❌ WASM setup failed.")
        return

    token = None
    if hasattr(s, 'session_data') and s.session_data.get("token"):
        token = s.session_data["token"]
    if not token:
        token_msg = await client.ask(message.chat.id, "🔑 Send CLASSPLUS_TOKEN:", timeout=300)
        token = token_msg.text.strip()
        if not token:
            await message.reply_text("❌ Token required!")
            return

    await message.reply_text("📂 <b>Send the .txt file</b>\n\nI'll download & send videos/PDFs here.")
    doc = await client.ask(message.chat.id, "⏳ Waiting for .txt file...", timeout=300)
    if not doc.document or not doc.document.file_name.endswith('.txt'):
        await message.reply_text("❌ Valid .txt file bhejo!")
        return

    txt_path = await doc.download()
    with open(txt_path, "r", encoding="utf-8") as f:
        lines = f.readlines()
    os.remove(txt_path)

    entries = []
    for line in lines:
        line = line.strip()
        if not line or line.startswith("📁") or line.startswith("="):
            continue
        if line.startswith("🎬") or line.startswith("📄"):
            icon = line[0]
            rest = line[1:].strip()
            if ": " in rest:
                name, url_part = rest.split(": ", 1)
                name = clean_name(name)
                hash_val = None
                if "#HASH=" in url_part:
                    url_part, hash_val = url_part.split("#HASH=", 1)
                url_part = url_part.strip()
                if url_part.startswith("http"):
                    entries.append({"icon": icon, "name": name, "url": url_part, "hash": hash_val})

    if not entries:
        await message.reply_text("❌ No valid entries!")
        return

    vid_count = sum(1 for e in entries if e["icon"] == "🎬")
    pdf_count = sum(1 for e in entries if e["icon"] == "📄")
    status = await message.reply_text(
        f"📊 <b>Queue Ready</b>\n\n"
        f"🎬 Videos: {vid_count}\n"
        f"📄 PDFs: {pdf_count}\n"
        f"📦 Total: {len(entries)}\n\n"
        f"⚡ Starting Turbo Mode...\n"
        f"🛑 Use /stop to cancel\n"
        f"⏭️ Use /skip to skip current",
        parse_mode=ParseMode.HTML
    )
    await asyncio.sleep(2)

    ok = fail = 0
    total = len(entries)
    last_update = 0

    for idx, entry in enumerate(entries, 1):
        # Check stop flag
        if STOP_FLAG:
            await message.reply_text(f"🛑 <b>Download stopped at {idx}/{total}</b>")
            break
        
        # Check skip flag
        if SKIP_FLAG:
            SKIP_FLAG = False
            await message.reply_text(f"⏭️ <b>Skipped: {entry['name'][:40]}</b>")
            fail += 1
            continue

        name = entry["name"]
        icon = entry["icon"]
        url = entry["url"]
        h = entry["hash"]

        # Update stats
        CURRENT_STATS.update({"idx": idx, "total": total, "ok": ok, "fail": fail, "name": name})

        # Update status every 5 items
        if idx - last_update >= 5 or idx == total:
            try:
                await status.edit_text(
                    f"🔄 <b>[{idx}/{total}]</b>\n"
                    f"{'🎬' if icon == '🎬' else '📄'} {name[:40]}\n\n"
                    f"✅ {ok} | ❌ {fail}\n"
                    f"⚡ 20x Parallel"
                )
                last_update = idx
            except FloodWait as e:
                await asyncio.sleep(e.value)
            except:
                pass

        try:
            if icon == "📄":
                path = os.path.join(TEMP_DIR, f"{name}.pdf")
                success = await asyncio.to_thread(download_pdf, url, path)
                if success:
                    try:
                        await client.send_document(
                            message.chat.id, path,
                            caption=f"📄 <b>{name}</b>\n\nIndex: {idx}/{total}"
                        )
                        ok += 1
                    except FloodWait as e:
                        await asyncio.sleep(e.value)
                        await client.send_document(message.chat.id, path, caption=f"📄 {name}")
                        ok += 1
                    os.remove(path)
                else:
                    fail += 1

            elif icon == "🎬":
                path = os.path.join(TEMP_DIR, f"{name}.mp4")
                thumb_path = os.path.join(TEMP_DIR, f"{name}_thumb.jpg")
                
                signed = get_signed_url(token, h) if h else url
                if not signed:
                    signed = url
                
                is_enc = "_encn" in signed or "&o1=" in signed
                success = False

                if is_enc:
                    key, iv = get_key_iv_cached(signed)
                    if key:
                        success = await download_encrypted_video_fast(signed, key, iv, token, path)
                else:
                    success = await asyncio.to_thread(download_plain_video, signed, token, path)

                if success:
                    # ⚡ OPTIMIZED UPLOAD - Pre-calculate metadata
                    dur, w, h_dim = await asyncio.to_thread(get_video_info, path)
                    thumb = await asyncio.to_thread(generate_thumbnail, path, thumb_path)
                    
                    try:
                        # FAST UPLOAD - All metadata pre-set
                        await client.send_video(
                            message.chat.id, path,
                            caption=(f"🎬 <b>{name}</b>\n\n"
                                     f"Index: {idx}/{total}\n"
                                     f"Batch: Course\n"
                                     f"Extracted By: 🇮🇳❤️"),
                            duration=int(dur) if dur > 0 else None,
                            width=w if w > 0 else 1280,
                            height=h_dim if h_dim > 0 else 720,
                            thumb=thumb,
                            supports_streaming=True,
                            parse_mode=ParseMode.HTML
                        )
                        ok += 1
                    except FloodWait as e:
                        await asyncio.sleep(e.value)
                        await client.send_video(message.chat.id, path, caption=f"🎬 {name}")
                        ok += 1
                else:
                    fail += 1

                for p in [path, thumb_path]:
                    if os.path.exists(p):
                        try:
                            os.remove(p)
                        except:
                            pass

        except FloodWait as e:
            await asyncio.sleep(e.value)
            fail += 1
        except Exception as e:
            fail += 1
            print(f"Error: {name} - {e}")

        # Minimal delay
        await asyncio.sleep(1)

    # Final summary
    try:
        await status.edit_text(
            f"🎉 <b>COMPLETE!</b>\n\n"
            f"Total: {total}\n"
            f"✅ Success: {ok}\n"
            f"❌ Failed: {fail}"
        )
    except:
        await message.reply_text(f"✅ Done! Success: {ok}, Failed: {fail}")

# ============ RUN ============
from flask import Flask
import threading

# ============ RENDER WEB SERVER (Port binding for free hosting) ============
flask_app = Flask(__name__)

@flask_app.route('/')
def home():
    return f"<h1>✅ Bot is Running!</h1><p>Time: {now()}</p>"

@flask_app.route('/health')
def health():
    return {"status": "ok"}

def run_flask():
    port = int(os.environ.get("PORT", 8080))
    flask_app.run(host="0.0.0.0", port=port)

# ============ RUN ============
if __name__ == "__main__":
    print("🤖 Bot Starting...")
    print(f"📂 Temp: {TEMP_DIR}")
    print(f"🔐 WASM: {'✅' if os.path.exists(WASM_PATH) else '❌'}")
    
    # Start Flask server in background thread (for Render)
    flask_thread = threading.Thread(target=run_flask, daemon=True)
    flask_thread.start()
    print(f"🌐 Web server started on PORT {os.environ.get('PORT', 8080)}")
    
    # Start Telegram bot
    app.run()
