# -*- coding: utf-8 -*-
"""
ClipTranslate - 划词自动翻译浮窗（纯 ctypes，无第三方依赖）
- 全局鼠标钩子监听左键按下/抬起，拖动选中文字松手即翻译
- 通过临时 Ctrl+C 抓取选中文本，随后还原/保留剪贴板
- 通过 OpenAI 兼容接口翻译（云端可选、本地可选；默认纯离线词库）
- 置顶分层窗口显示译文，跟随鼠标，超时自动关闭、点击关闭
"""
import ctypes
from ctypes import wintypes, Structure, c_void_p, CFUNCTYPE, c_ssize_t, c_wchar_p
import threading
import time
import urllib.request
import json
import os
import sqlite3
import re
import hashlib

# ---------------- 敏感信息防护（通用，不依赖具体 token 前缀）----------------
# 原则：任何可能被当作凭据/隐私的内容一律不翻译、不缓存、不写日志。
_SECRET_PATTERNS = [
    re.compile(r"gh[pousr]_[A-Za-z0-9]{16,}"),          # GitHub token
    re.compile(r"github_pat_[A-Za-z0-9_]{16,}"),         # GitHub fine-grained PAT
    re.compile(r"sk-[A-Za-z0-9_-]{16,}"),                # OpenAI/云风格 key
    re.compile(r"AKIA[0-9A-Z]{16}"),                     # AWS access key
    re.compile(r"ASIA[0-9A-Z]{16}"),
    re.compile(r"AIza[0-9A-Za-z_-]{30,}"),               # Google API key
    re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),         # Slack token
    re.compile(r"eyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}"),  # JWT（header.payload 两段即判定）
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),   # PEM 私钥
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/-]{16,}"),  # Bearer 头
]
# 语义标记：含这些词且带赋值/分隔，视为凭据（password=xxx、api_key: xxx）
_CRED_ASSIGN = re.compile(r"(?i)(api[_-]?key|secret|passwd|password|token|credential|private[_-]?key|access[_-]?key)\s*[:=]\s*\S{6,}")
# 高熵长串：>=24 位、同时含大小写和数字、无空格（覆盖未知 token 格式）
_HIGH_ENTROPY = re.compile(r"[A-Za-z0-9+/=_-]{24,}")

def is_sensitive(s):
    """通用敏感信息检测：命中任一规则即为敏感。宁可漏翻，不可泄露。"""
    if not s or len(s) > 2000:
        return bool(s and len(s) > 2000)
    for p in _SECRET_PATTERNS:
        if p.search(s):
            return True
    if _CRED_ASSIGN.search(s):
        return True
    for m in _HIGH_ENTROPY.findall(s):
        if any(c.isupper() for c in m) and any(c.islower() for c in m) and any(c.isdigit() for c in m):
            return True
    return False

def redact(s, keep=0):
    """日志脱敏：默认只给长度+哈希前缀，绝不回显原文。keep>0 时保留前 keep 字符。"""
    if s is None:
        return ""
    s = str(s)
    h = hashlib.sha256(s.encode("utf-8", "replace")).hexdigest()[:8]
    head = s[:keep] if keep and not is_sensitive(s) else ""
    return "len=%d#%s%s" % (len(s), h, (" "+head) if head else "")

# ---------------- 配置 ----------------
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CFG_PATH = os.path.join(BASE_DIR, "llm_config.json")

# 云端通道（天翼云云智助手，OpenAI 兼容）。填好 api_key 和 model 后自动优先使用。
CLOUD_LLM = {
    "name": "cloud",
    "url": "https://ai.ctaigw.cn/v1/chat/completions",
    "model": "",
    "api_key": "",
    "timeout": 60,
}
# 本地通道（OpenAI 兼容接口，如 llama-server / Ollama），云端失败或未配置时回落。
# 实际地址请在 llm_config.json 的 local_url / local_model 中配置。
LOCAL_LLM = {
    "name": "local",
    "url": "http://127.0.0.1:8080/v1/chat/completions",
    "model": "",
    "api_key": "",
    "timeout": 90,
}

def _load_cfg():
    global CLOUD_LLM, LOCAL_LLM
    try:
        if os.path.exists(CFG_PATH):
            with open(CFG_PATH, encoding="utf-8") as f:
                c = json.load(f)
            for k in ("url", "model", "api_key"):
                if isinstance(c.get(k), str):
                    CLOUD_LLM[k] = c[k].strip()
            # 安全：云端 URL 非本地回环时必须 HTTPS，避免 api_key 经明文 HTTP 发出
            u = CLOUD_LLM.get("url", "")
            host = re.sub(r"^https?://", "", u, flags=re.I).split("/")[0].split(":")[0].lower()
            if u.lower().startswith("http://") and host not in ("localhost", "127.0.0.1", "::1"):
                log("insecure cloud URL rejected (HTTP): " + redact(u))
                CLOUD_LLM["url"] = ""
                CLOUD_LLM["api_key"] = ""   # 一并禁用云端通道，杜绝明文外发
            if isinstance(c.get("timeout"), int) and c["timeout"] > 0:
                CLOUD_LLM["timeout"] = c["timeout"]
            CLOUD_LLM["prefer_local"] = bool(c.get("prefer_local"))
            # 本地模型地址也可在配置里覆盖（分享给别人时按自己环境填）
            for ck, lk in (("local_url", "url"), ("local_model", "model"),
                           ("local_timeout", "timeout")):
                v = c.get(ck)
                if ck == "local_timeout":
                    if isinstance(v, int) and v > 0:
                        LOCAL_LLM[lk] = v
                elif isinstance(v, str) and v.strip():
                    LOCAL_LLM[lk] = v.strip()
    except Exception as e:
        log("load cfg ERR: " + str(e)[:80])
    return CLOUD_LLM

def _channels():
    """返回已配置的翻译通道。默认零配置时为空 → 只用词库，未命中给「未收录」卡片。"""
    cfg = _load_cfg()
    chans = []
    # 云端：必须同时有 key 和 model；prefer_local=True 时跳过
    if cfg["api_key"] and cfg["model"] and not cfg.get("prefer_local"):
        chans.append(dict(cfg))
    # 本地：必须配置了 local_model 才启用，避免默认去连 127.0.0.1 白白超时
    if LOCAL_LLM.get("model"):
        chans.append(dict(LOCAL_LLM))
    return chans

# ---------------- 本地词典缓存 ----------------
CACHE_DB = os.path.join(BASE_DIR, "dict_cache.db")
# 写入开关：模块默认允许（供 warm_dict.py 预热写库）；主程序 main() 启动后置 False，
# 使运行时「复制/框选翻译」严格只读——用户复制的任何内容都不会写进词库。
ALLOW_CACHE_WRITE = True

def _cache_conn():
    c = sqlite3.connect(CACHE_DB, timeout=15)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("CREATE TABLE IF NOT EXISTS entries "
              "(word TEXT PRIMARY KEY, data TEXT NOT NULL, ts INTEGER)")
    return c

def cache_get(word):
    try:
        w = (word or "").strip().lower()
        if not w:
            return None
        c = _cache_conn()
        row = c.execute("SELECT data FROM entries WHERE word=?", (w,)).fetchone()
        c.close()
        return json.loads(row[0]) if row else None
    except Exception:
        return None

def cache_put(word, data):
    # 运行时只读：主程序关闭写入后，任何调用都被拒绝（含敏感信息兜底）
    if not ALLOW_CACHE_WRITE or is_sensitive(word):
        return
    try:
        w = (word or "").strip().lower()
        if not w:
            return
        c = _cache_conn()
        c.execute("INSERT OR REPLACE INTO entries(word,data,ts) VALUES(?,?,?)",
                  (w, json.dumps(data, ensure_ascii=False), int(time.time())))
        c.commit()
        c.close()
    except Exception as e:
        log("cache_put ERR: " + str(e)[:60])

def cache_count():
    try:
        c = _cache_conn()
        n = c.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
        c.close()
        return n
    except Exception:
        return -1
SYS_PROMPT = (
    "You are a professional bilingual dictionary (like Cambridge/Oxford). Given a word or short "
    "phrase, produce a rich dictionary entry in Simplified Chinese. Reply with ONLY one JSON object, "
    "no markdown fence, no extra text, matching this schema:\n"
    '{"word":"<original text>","phonetic":{"uk":"<UK IPA like /trænz/>",'
    '"us":"<US IPA>"},"summary":"<1-3 sentence overview in Chinese>",'
    '"senses":[{"pos":"<词性中文>","pos_en":"<adj/n/v/...>","def":"<核心释义>",'
    '"note":"<简短补充,可为空>","collocations":[{"en":"<English collocation>","zh":"<中文>"}],'
    '"examples":[{"en":"<English example sentence>","zh":"<中文翻译>"}]}]}\n'
    "Rules:\n"
    "1. senses: give 2-3 senses whenever the word has multiple meanings; each sense = one part of "
    "speech + one meaning. Use a separate sense for each distinct part of speech (adj/n/v/abbr...).\n"
    "2. phonetic: ALWAYS provide standard IPA for English words (uk and us). Only leave empty for "
    "non-English input or unknown words.\n"
    "3. collocations: 1-2 typical collocations; examples: 1-2 natural example sentences with Chinese "
    "translation.\n"
    "4. keep every field short and factual; do not invent meanings.\n"
    "If the input is Chinese, translate into English and keep the same schema.\n"
    "Example input: \"run\"\n"
    "Example output: {\"word\":\"run\",\"phonetic\":{\"uk\":\"/rʌn/\",\"us\":\"/rʌn/\"},"
    "\"summary\":\"run 是高频多义词，最常见义为跑步，也可指经营、运行、流动。\","
    "\"senses\":[{\"pos\":\"动词\",\"pos_en\":\"v\",\"def\":\"跑；奔跑\","
    "\"note\":\"最常用义\",\"collocations\":[{\"en\":\"run fast\",\"zh\":\"跑得快\"}],"
    "\"examples\":[{\"en\":\"I run every morning.\",\"zh\":\"我每天早上跑步。\"}]},"
    "{\"pos\":\"动词\",\"pos_en\":\"v\",\"def\":\"经营；管理\",\"note\":\"商业场景\","
    "\"collocations\":[{\"en\":\"run a business\",\"zh\":\"经营企业\"}],"
    "\"examples\":[{\"en\":\"She runs a small shop.\",\"zh\":\"她经营一家小店。\"}]},"
    "{\"pos\":\"名词\",\"pos_en\":\"n\",\"def\":\"一段跑步；连续一段时间\",\"note\":\"\","
    "\"collocations\":[{\"en\":\"a quick run\",\"zh\":\"快速跑一趟\"}],"
    "\"examples\":[{\"en\":\"Let's go for a run.\",\"zh\":\"我们去跑一跑吧。\"}]}]}\n"
    "Now produce the entry for the user's input following exactly that shape."
)
MIN_LEN = 2
MAX_LEN = 500
MIN_DRAG = 12          # 按下到抬起最小拖动像素，低于此视为单击不触发
POPUP_MS = 60000   # 词典卡片停留 60 秒
VK_CONTROL = 0x11
VK_C = 0x43
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
WH_MOUSE_LL = 14
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
HC_ACTION = 0

# ---------------- Win32 声明 ----------------
u32 = ctypes.windll.user32
k32 = ctypes.windll.kernel32
g32 = ctypes.windll.gdi32

k32.GlobalAlloc.restype = c_void_p
k32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
k32.GlobalLock.restype = c_void_p
k32.GlobalLock.argtypes = [c_void_p]
k32.GlobalUnlock.argtypes = [c_void_p]
k32.GlobalFree.argtypes = [c_void_p]
k32.GetModuleHandleW.restype = c_void_p
k32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
g32.CreateSolidBrush.restype = c_void_p
g32.CreateSolidBrush.argtypes = [wintypes.DWORD]
g32.CreateFontW.restype = c_void_p
g32.DeleteObject.argtypes = [c_void_p]
g32.SetTextColor.restype = wintypes.DWORD
g32.SetTextColor.argtypes = [c_void_p, wintypes.DWORD]
g32.SetBkMode.argtypes = [c_void_p, ctypes.c_int]
g32.SelectObject.restype = c_void_p
g32.SelectObject.argtypes = [c_void_p, c_void_p]

u32.GetClipboardData.restype = c_void_p
u32.SetClipboardData.restype = c_void_p
u32.SetClipboardData.argtypes = [wintypes.UINT, c_void_p]
u32.SetWindowsHookExW.restype = c_void_p
u32.CallNextHookEx.restype = c_ssize_t
u32.CallNextHookEx.argtypes = [c_void_p, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
u32.UnhookWindowsHookEx.argtypes = [c_void_p]
u32.CreateWindowExW.restype = c_void_p
u32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    c_void_p, c_void_p, c_void_p, c_void_p]
u32.BeginPaint.restype = c_void_p
u32.BeginPaint.argtypes = [c_void_p, c_void_p]
u32.EndPaint.argtypes = [c_void_p, c_void_p]
u32.GetClientRect.argtypes = [c_void_p, c_void_p]
u32.FillRect.argtypes = [c_void_p, c_void_p, c_void_p]
u32.DrawTextW.argtypes = [c_void_p, wintypes.LPCWSTR, ctypes.c_int, c_void_p, wintypes.UINT]
u32.DefWindowProcW.restype = c_ssize_t
u32.DefWindowProcW.argtypes = [c_void_p, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
u32.DestroyWindow.argtypes = [c_void_p]
u32.ShowWindow.argtypes = [c_void_p, ctypes.c_int]
u32.UpdateWindow.argtypes = [c_void_p]
u32.SetTimer.argtypes = [c_void_p, ctypes.c_uint, wintypes.UINT, c_void_p]
u32.SetTimer.restype = ctypes.c_size_t
u32.KillTimer.argtypes = [c_void_p, ctypes.c_uint]
u32.PostMessageW.argtypes = [c_void_p, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
u32.SetLayeredWindowAttributes.argtypes = [c_void_p, wintypes.DWORD, ctypes.c_byte, wintypes.DWORD]
u32.RegisterClassExW.restype = wintypes.ATOM
u32.GetSystemMetrics.argtypes = [ctypes.c_int]
u32.AddClipboardFormatListener.argtypes = [c_void_p]
u32.RemoveClipboardFormatListener.argtypes = [c_void_p]
u32.GetCursorPos.argtypes = [c_void_p]
u32.InvalidateRect.argtypes = [c_void_p, c_void_p, wintypes.BOOL]
u32.SetWindowsHookExW.argtypes = [ctypes.c_int, c_void_p, c_void_p, wintypes.DWORD]
u32.UnhookWindowsHookEx.argtypes = [c_void_p]
u32.GetMessageW.argtypes = [c_void_p, c_void_p, wintypes.UINT, wintypes.UINT]  # hwnd filter 传 0
u32.GetMessageW.restype = wintypes.LONG
u32.TranslateMessage.argtypes = [c_void_p]
u32.DispatchMessageW.argtypes = [c_void_p]

# 结构体
class POINT(Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

class MSLLHOOKSTRUCT(Structure):
    _fields_ = [
        ("pt", POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]

class RECT(Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                ("right", wintypes.LONG), ("bottom", wintypes.LONG)]

class PAINTSTRUCT(Structure):
    _fields_ = [("hdc", c_void_p), ("fErase", wintypes.BOOL),
                ("rcPaint", RECT), ("fRestore", wintypes.BOOL),
                ("fIncUpdate", wintypes.BOOL), ("rgbReserved", ctypes.c_byte * 32)]

class WNDCLASSEXW(Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT), ("style", wintypes.UINT),
        ("lpfnWndProc", c_void_p), ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int), ("hInstance", c_void_p),
        ("hIcon", c_void_p), ("hCursor", c_void_p),
        ("hbrBackground", c_void_p), ("lpszMenuName", c_wchar_p),
        ("lpszClassName", c_wchar_p), ("hIconSm", c_void_p),
    ]

HOOKPROC = CFUNCTYPE(c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
WNDPROC = CFUNCTYPE(c_ssize_t, c_void_p, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

# 窗口样式常量
WS_POPUP = 0x80000000
WS_VISIBLE = 0x10000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
WM_PAINT = 0x000F
WM_ERASEBKGND = 0x0014
WM_LBUTTONDOWN_C = 0x0201
WM_DESTROY = 0x0002
WM_TIMER = 0x0113
WM_CLOSE = 0x0010
LWA_ALPHA = 0x00000002
FW_NORMAL = 400
TRANSPARENT = 1
DT_WORDBREAK = 0x0010
DT_LEFT = 0x0000

BK_COLOR = 0x1E1E1E
FG_COLOR = 0xF2F2F2
PAD = 14
FONT_SIZE = 20
WIN_W = 440
MIN_H = 70

log_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "clip_translate.log")
def log(msg):
    try:
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(time.strftime("%H:%M:%S") + " " + msg + "\n")
    except Exception:
        pass

# ---------------- 剪贴板 ----------------
def _set_clipboard_text(text):
    if not u32.OpenClipboard(0):
        return False
    try:
        u32.EmptyClipboard()
        data = text.encode("utf-16-le") + b"\x00\x00"
        h = k32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        p = k32.GlobalLock(h)
        ctypes.memmove(p, data, len(data))
        k32.GlobalUnlock(h)
        u32.SetClipboardData(CF_UNICODETEXT, h)
        return True
    finally:
        u32.CloseClipboard()

def _get_clipboard_text():
    if not u32.OpenClipboard(0):
        return None
    try:
        h = u32.GetClipboardData(CF_UNICODETEXT)
        if not h:
            return None
        p = k32.GlobalLock(h)
        s = ctypes.wstring_at(p)
        k32.GlobalUnlock(h)
        return s
    finally:
        u32.CloseClipboard()

def grab_selection():
    """临时 Ctrl+C 抓取选中文字；无论成功与否都还原用户原剪贴板内容。"""
    backup = _get_clipboard_text()
    u32.OpenClipboard(0); u32.EmptyClipboard(); u32.CloseClipboard()
    time.sleep(0.04)
    u32.keybd_event(VK_CONTROL, 0, 0, 0)
    u32.keybd_event(VK_C, 0, 0, 0)
    u32.keybd_event(VK_C, 0, 2, 0)
    u32.keybd_event(VK_CONTROL, 0, 2, 0)
    time.sleep(0.16)
    selected = _get_clipboard_text()
    valid = bool(selected and MIN_LEN <= len(selected.strip()) <= MAX_LEN
                 and any(ch.isalpha() for ch in selected))
    # 抓取阶段不覆盖用户剪贴板：抓取后一律还原原内容。
    # 用户点击浮动「复制并翻译」按钮时才会把选中文本写入剪贴板（那是主动行为）。
    if backup is not None:
        _set_clipboard_text(backup)
    return selected.strip() if valid else None

# ---------------- 翻译 ----------------
def _build_payload(text, sys_prompt, model, no_think=False):
    p = {
        "model": model,
        "messages": [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": text},
        ],
        "max_tokens": 1600, "temperature": 0.3, "stream": False,
    }
    if no_think:
        # 关闭思考过程：省 token（每次数百）、也更快。仅云端支持。
        p["thinking"] = {"type": "disabled"}
    return p

def _usage_tokens(obj):
    """从 OpenAI 兼容响应里取 total_tokens；拿不到返回 0。"""
    try:
        u = obj.get("usage") or {}
        return int(u.get("total_tokens") or 0)
    except Exception:
        return 0

def _chat_once(text, sys_prompt, ch):
    """返回 (content, tokens)：文本 + 本次调用消耗的 token 数。"""
    payload = _build_payload(text, sys_prompt, ch["model"], no_think=bool(ch.get("api_key")))
    headers = {
        "Content-Type": "application/json",
        # 天翼云文档要求带 UA，否则可能被安全护栏拦截
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/58.0.3029.110 Safari/537.36",
    }
    if ch.get("api_key"):
        headers["Authorization"] = "Bearer " + ch["api_key"]
    req = urllib.request.Request(
        ch["url"], data=json.dumps(payload).encode("utf-8"), headers=headers)
    with urllib.request.urlopen(req, timeout=ch.get("timeout", 60)) as resp:
        obj = json.loads(resp.read().decode("utf-8"))
    return obj["choices"][0]["message"]["content"].strip(), _usage_tokens(obj)

def _chat(text, sys_prompt, timeout=None):
    """按通道顺序尝试：云端(若配置) → 本地。返回 (content, tokens, ch_name)。"""
    last_err = None
    for ch in _channels():
        for attempt in range(2):
            try:
                out, tokens = _chat_once(text, sys_prompt, ch)
                log("chat ok via %s/%d tokens=%d" % (ch["name"], attempt + 1, tokens))
                return out, tokens, ch["name"]
            except Exception as e:
                last_err = e
                log("chat %s retry %d: %s" % (ch["name"], attempt + 1, str(e)[:80]))
                time.sleep(1)
        log("channel %s failed, fallback" % ch["name"])
    raise last_err

def _extract_json(s):
    """从模型输出中抠出 JSON（容忍 ```json 围栏、前后废话、尾随逗号、缺右括号）。"""
    s = (s or "").strip()
    if "```" in s:
        parts = s.split("```")
        if len(parts) >= 3:
            s = parts[1]
        else:
            s = parts[0] if parts[0].strip() else parts[-1]
        s = s.strip()
        if s[:4].lower() == "json":
            s = s[4:].strip()
    i = s.find("{")
    if i > 0:
        s = s[i:]
    j = s.rfind("}")
    if j > 0:
        s = s[:j + 1]
    # 常见瑕疵：尾随逗号
    for bad, good in ((",}", "}"), (",]", "]"), (", }", "}"), (", ]", "]")):
        s = s.replace(bad, good)
    try:
        return json.loads(s)
    except Exception:
        # 末尾被截断时，尝试补全括号后再解析
        for tail in ("}]}", "}]}}", "}}}", "]", ""):
            try:
                return json.loads(s + tail)
            except Exception:
                continue
        raise

STRUCT_PROMPT = SYS_PROMPT + (
    "\nSTRICT: output ONE line of compact valid JSON only. No markdown, no code fence, "
    "no comments, no trailing commas, no double quotes inside any string value. "
    "Keep every text field under 24 Chinese characters. Max 2 senses, 1 collocation and "
    "1 example per sense."
)

def translate_entry(text):
    """缓存优先；未命中再按需调模型。返回 (data, source, tokens)。
    source: 'cache' 本地词库 / 'cloud' 云端模型 / 'local' 本地模型 / 'miss' 未收录(未配模型)。
    tokens: 本次输出消耗的 token 数（词库命中恒为 0）。
    """
    key = (text or "").strip()
    cached = cache_get(key)
    if cached:
        log("cache hit: " + redact(key))
        return cached, "cache", int(cached.get("_gen_tokens") or 0)
    # 未配置任何模型通道：默认零配置模式，直接给出明确的「未收录」卡片，不联网、不报错
    chans = _channels()
    if not chans:
        log("miss (no model configured): " + redact(key))
        return ({"word": key, "summary": "本地词库未收录此词；未配置翻译模型。",
                 "senses": [], "phonetic": {}}, "miss", 0)
    used = 0
    for prompt, tag in ((SYS_PROMPT, "normal"), (STRUCT_PROMPT, "strict")):
        raw, tokens, src = _chat(text, prompt)
        used += tokens
        try:
            data = _extract_json(raw)
            if not isinstance(data, dict):
                raise ValueError("not object")
            data.setdefault("word", text.strip())
            data.setdefault("summary", "")
            if not isinstance(data.get("senses"), list):
                data["senses"] = []
            cache_put(key, data)
            return data, src, used
        except Exception as e:
            log("json parse %s: %s raw=%s" % (tag, str(e)[:60], redact(raw)))
    plain, tokens, src = _chat(text, "Translate the user's text into Simplified Chinese. "
                               "Output only the translation, no explanation.")
    used += tokens
    return ({"word": text.strip(), "summary": plain, "senses": [], "phonetic": {}},
            src, used)

# ---------------- 词典卡片浮窗 ----------------
_font_family = "Microsoft YaHei UI"
CARD_W = 520
CARD_PAD = 22
CARD_MARGIN = 24
COL_BG = 0xF7F7F8
COL_FG = 0x1F1F1F
COL_DIM = 0x5F6368
COL_ACCENT = 0x1A73E8
COL_LINE = 0xE3E3E6
DT_NOPREFIX = 0x0800
DT_CALCRECT = 0x0400
DT_CENTER = 0x0001
DT_VCENTER = 0x0004
DT_SINGLELINE = 0x0020

u32.GetDC.restype = c_void_p
u32.GetDC.argtypes = [c_void_p]
u32.ReleaseDC.argtypes = [c_void_p, c_void_p]
u32.SetWindowRgn.argtypes = [c_void_p, c_void_p, wintypes.BOOL]
g32.CreateRoundRectRgn.restype = c_void_p
g32.CreateRoundRectRgn.argtypes = [ctypes.c_int] * 6
g32.CreateFontW.argtypes = [ctypes.c_int] * 5 + [wintypes.DWORD] * 8 + [wintypes.LPCWSTR]

_popup_hwnd = None
_popup_ready = threading.Event()
_card = {"data": {}, "scale": 1.0, "source": "", "tokens": 0}
_class_registered = {"v": False}

def _font(size, bold=False):
    return g32.CreateFontW(-int(size), 0, 0, 0, 700 if bold else 400, 0, 0, 0,
                           0, 0, 0, 0, 0, c_wchar_p(_font_family))

def _blocks(data, scale=1.0):
    """把词典 dict 拆成绘制块：title/lang/word/phon/summary/section/sense/bullet/line/hint"""
    def s(v):
        return max(11, int(round(v * scale)))
    B = []
    def add(**kw):
        d = dict(kind="text", indent=0, space=6, bold=False, color=COL_FG, text="")
        d.update(kw)
        B.append(d)
    add(kind="title", text="翻译", size=s(21), bold=True, color=COL_ACCENT, space=0)
    add(kind="lang", text="自动检测   →   中文（简体）", size=s(13), color=COL_DIM, space=7)
    # 来源徽标：本地词库(绿) / 云端模型(橙) / 本地模型(蓝) / 未收录(灰)
    src = _card.get("source", "")
    tokens = _card.get("tokens", 0)
    badge = {
        # COLORREF = 0x00BBGGRR，下面是「RGB 显示色」对应的 BGR 值
        "cache": ("● 本地词库 · %d token" % tokens, 0x2E7D32),   # 显示绿 #327D2E
        "cloud": ("● 云端模型 · %d token" % tokens, 0x1A87E8),  # 显示橙 #E8871A
        "local": ("● 本地模型 · %d token" % tokens, 0x1A6FC8),  # 显示橙 #C86F1A
        "miss":  ("● 未收录 · 未配置模型", COL_DIM),
    }.get(src)
    if badge:
        add(kind="source", text=badge[0], size=s(12), bold=True,
            color=badge[1], space=6)
    add(kind="line", text="", size=1, color=COL_LINE, space=13)
    word = (data.get("word") or "").strip()
    if word:
        add(kind="word", text=word, size=s(25), bold=True, space=15)
    ph = data.get("phonetic") or {}
    uk = (ph.get("uk") or "").strip()
    us = (ph.get("us") or "").strip()
    if uk or us:
        parts = []
        if uk:
            parts.append("英 " + uk)
        if us:
            parts.append("美 " + us)
        add(kind="phon", text="音标：" + "，".join(parts), size=s(13), color=COL_DIM, space=7)
    summary = (data.get("summary") or "").strip()
    if summary:
        add(kind="summary", text=summary, size=s(15), space=10)
    senses = data.get("senses") or []
    if senses:
        add(kind="section", text="核心含义及用法", size=s(16), bold=True, space=17)
    for idx, sn in enumerate(senses, 1):
        pos = (sn.get("pos") or "").strip()
        pos_en = (sn.get("pos_en") or "").strip()
        d = (sn.get("def") or "").strip()
        note = (sn.get("note") or "").strip()
        head = "%d. %s%s：%s" % (idx, pos,
                                 ("（%s）" % pos_en) if pos_en else "", d)
        if note:
            head += "（%s）" % note
        add(kind="sense", text=head, size=s(15), bold=True, space=13)
        for c in (sn.get("collocations") or []):
            en = (c.get("en") or "").strip()
            zh = (c.get("zh") or "").strip()
            if en:
                add(kind="bullet", indent=16, size=s(14), color=COL_DIM, space=6,
                    text="搭配：" + en + (("（%s）" % zh) if zh else ""))
        for e in (sn.get("examples") or []):
            en = (e.get("en") or "").strip()
            zh = (e.get("zh") or "").strip()
            if en:
                add(kind="bullet", indent=16, size=s(14), color=COL_DIM, space=6,
                    text="例句：" + en + (("（%s）" % zh) if zh else ""))
    add(kind="line", text="", size=1, color=COL_LINE, space=17)
    add(kind="hint", text="点右上角复制 / × 关闭", size=s(12), color=COL_DIM, space=9)
    return B

# 右上角按钮（复制 / 关闭）的点击区域，坐标相对卡片客户区
BTN_COPY = {"x1": 0, "y1": 0, "x2": 0, "y2": 0}
BTN_CLOSE = {"x1": 0, "y1": 0, "x2": 0, "y2": 0}
_BTN_TOP = 14
_BTN_H = 26
_BTN_CLOSE_W = 30
_BTN_COPY_W = 52
_BTN_GAP = 8

def _buttons(width):
    """返回 (copy_rect, close_rect)；按钮置于卡片右上角。"""
    close_x2 = width - CARD_PAD
    close_x1 = close_x2 - _BTN_CLOSE_W
    copy_x2 = close_x1 - _BTN_GAP
    copy_x1 = copy_x2 - _BTN_COPY_W
    return ((copy_x1, _BTN_TOP, copy_x2, _BTN_TOP + _BTN_H),
            (close_x1, _BTN_TOP, close_x2, _BTN_TOP + _BTN_H))

def _in_rect(x, y, r):
    return r[0] <= x <= r[2] and r[1] <= y <= r[3]

def _entry_text(data):
    """把词典条目拼成可复制的纯文本。"""
    L = []
    word = (data.get("word") or "").strip()
    if word:
        L.append(word)
    ph = data.get("phonetic") or {}
    uk = (ph.get("uk") or "").strip()
    us = (ph.get("us") or "").strip()
    if uk or us:
        L.append("英 " + uk + "   美 " + us)
    summary = (data.get("summary") or "").strip()
    if summary:
        L.append(summary)
    senses = data.get("senses") or []
    if senses:
        L.append("")
        L.append("核心含义及用法")
        for i, sn in enumerate(senses, 1):
            pos = (sn.get("pos") or "").strip()
            pos_en = (sn.get("pos_en") or "").strip()
            d = (sn.get("def") or "").strip()
            head = "%d. %s%s：%s" % (i, pos, ("（%s）" % pos_en) if pos_en else "", d)
            L.append(head)
            for c in (sn.get("collocations") or []):
                en, zh = (c.get("en") or "").strip(), (c.get("zh") or "").strip()
                if en:
                    L.append("   搭配：" + en + (("（%s）" % zh) if zh else ""))
            for e in (sn.get("examples") or []):
                en, zh = (e.get("en") or "").strip(), (e.get("zh") or "").strip()
                if en:
                    L.append("   例句：" + en + (("（%s）" % zh) if zh else ""))
    return "\n".join(L).strip()

def _layout(hdc, blocks, width):
    """返回 [(y, h, block)], 总高度。用 DrawTextW DT_CALCRECT 精确测量换行高度。"""
    y = CARD_PAD
    out = []
    for b in blocks:
        y += b.get("space", 0)
        if b["kind"] == "line":
            h = 1
        else:
            text_w = width - 2 * CARD_PAD - b["indent"]
            f = _font(b["size"], b.get("bold"))
            old = g32.SelectObject(hdc, f)
            r = RECT(0, 0, max(40, text_w), 0)
            u32.DrawTextW(hdc, c_wchar_p(b["text"]), -1, ctypes.byref(r),
                          DT_LEFT | DT_WORDBREAK | DT_NOPREFIX | DT_CALCRECT)
            g32.SelectObject(hdc, old)
            g32.DeleteObject(f)
            h = max(b["size"] + 3, r.bottom - r.top)
        out.append((y, h, b))
        y += h
    return out, y + CARD_PAD

def _measure_card(data):
    """选择合适字号让卡片不超过屏幕高度，返回 (scale, total_height)。"""
    sh = u32.GetSystemMetrics(1)
    max_h = sh - 120
    sdc = u32.GetDC(None)
    try:
        for scale in (1.0, 0.96, 0.92, 0.88, 0.84, 0.80, 0.76, 0.72):
            blocks = _blocks(data, scale)
            _, total = _layout(sdc, blocks, CARD_W)
            if total <= max_h:
                return scale, total
        return 0.72, total
    finally:
        u32.ReleaseDC(None, sdc)

def _wndproc(hwnd, msg, wparam, lparam):
    if msg == WM_PAINT:
        ps = PAINTSTRUCT()
        u32.BeginPaint(hwnd, ctypes.byref(ps))
        hdc = ps.hdc
        rect = RECT()
        u32.GetClientRect(hwnd, ctypes.byref(rect))
        W, H = rect.right, rect.bottom
        bg = g32.CreateSolidBrush(COL_BG)
        u32.FillRect(hdc, ctypes.byref(rect), bg)
        g32.DeleteObject(bg)
        g32.SetBkMode(hdc, TRANSPARENT)
        laid, _ = _layout(hdc, _blocks(_card["data"], _card["scale"]), W)
        for y, h, b in laid:
            if y > H:
                break
            if b["kind"] == "line":
                lr = RECT(CARD_PAD, y, W - CARD_PAD, y + 1)
                lb = g32.CreateSolidBrush(b["color"])
                u32.FillRect(hdc, ctypes.byref(lr), lb)
                g32.DeleteObject(lb)
                continue
            f = _font(b["size"], b.get("bold"))
            old = g32.SelectObject(hdc, f)
            g32.SetTextColor(hdc, b["color"])
            tr = RECT(CARD_PAD + b["indent"], y, W - CARD_PAD, min(H, y + h + 2))
            u32.DrawTextW(hdc, c_wchar_p(b["text"]), -1, ctypes.byref(tr),
                          DT_LEFT | DT_WORDBREAK | DT_NOPREFIX)
            g32.SelectObject(hdc, old)
            g32.DeleteObject(f)
        # 右上角按钮：复制（浅蓝底）+ 关闭（浅灰底 ×）
        cr, xr = _buttons(W)
        f = _font(13, True)
        old = g32.SelectObject(hdc, f)
        g32.SetBkMode(hdc, TRANSPARENT)
        for r, bg, fg, label in (
                (cr, 0xD8E8FC, COL_ACCENT, "复制"),
                (xr, 0xEDEDEF, COL_DIM, "×")):
            br = g32.CreateSolidBrush(bg)
            u32.FillRect(hdc, ctypes.byref(
                RECT(r[0], r[1], r[2], r[3])), br)
            g32.DeleteObject(br)
            g32.SetTextColor(hdc, fg)
            tr = RECT(r[0], r[1], r[2], r[3])
            u32.DrawTextW(hdc, c_wchar_p(label), -1, ctypes.byref(tr),
                          DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX)
        g32.SelectObject(hdc, old)
        g32.DeleteObject(f)
        u32.EndPaint(hwnd, ctypes.byref(ps))
        return 0
    if msg == WM_ERASEBKGND:
        return 1
    if msg == WM_LBUTTONDOWN_C:
        x = lparam & 0xFFFF
        y = (lparam >> 16) & 0xFFFF
        rect = RECT()
        u32.GetClientRect(hwnd, ctypes.byref(rect))
        cr, xr = _buttons(rect.right)
        if _in_rect(x, y, cr):
            text = _entry_text(_card["data"])
            if _set_clipboard_text(text):
                u32.InvalidateRect(hwnd, None, True)
                log("copy button: %d chars" % len(text))
            return 0
        if _in_rect(x, y, xr) or msg == WM_CLOSE:
            u32.DestroyWindow(hwnd)
            return 0
        # 点卡片正文不再关闭，避免想复制/选中时误关
        return 0
    if msg == WM_CLOSE:
        u32.DestroyWindow(hwnd)
        return 0
    if msg == WM_TIMER:
        u32.KillTimer(hwnd, 1)
        u32.DestroyWindow(hwnd)
        return 0
    if msg == WM_DESTROY:
        u32.PostQuitMessage(0)
        return 0
    return u32.DefWindowProcW(hwnd, msg, wparam, lparam)

_wndproc_cb = WNDPROC(_wndproc)

def _popup_thread(data):
    global _popup_hwnd
    hinst = k32.GetModuleHandleW(None)
    if not _class_registered["v"]:
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = ctypes.cast(_wndproc_cb, c_void_p)
        wc.hInstance = hinst
        wc.lpszClassName = "ClipTranslatePopup"
        u32.RegisterClassExW(ctypes.byref(wc))
        _class_registered["v"] = True
    _card["data"] = data
    scale, height = _measure_card(data)
    _card["scale"] = scale
    sw, sh = u32.GetSystemMetrics(0), u32.GetSystemMetrics(1)
    px = max(CARD_MARGIN, sw - CARD_W - CARD_MARGIN)
    py = max(CARD_MARGIN, min(90, sh - height - CARD_MARGIN))
    hwnd = u32.CreateWindowExW(
        WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_LAYERED | WS_EX_NOACTIVATE,
        "ClipTranslatePopup", "ClipTranslate", WS_POPUP,
        px, py, CARD_W, height, 0, 0, hinst, 0)
    if not hwnd:
        log("CreateWindow failed: " + str(ctypes.get_last_error()))
        _popup_ready.set()
        return
    rgn = g32.CreateRoundRectRgn(0, 0, CARD_W + 1, height + 1, 18, 18)
    if rgn:
        u32.SetWindowRgn(hwnd, rgn, True)
    u32.SetLayeredWindowAttributes(hwnd, 0, 248, LWA_ALPHA)
    u32.ShowWindow(hwnd, 5)  # SW_SHOW
    u32.UpdateWindow(hwnd)
    _popup_hwnd = hwnd
    _popup_ready.set()
    u32.SetTimer(hwnd, 1, POPUP_MS, 0)
    log("card shown %dx%d at %d,%d scale=%.2f" % (CARD_W, height, px, py, scale))
    msg = wintypes.MSG()
    while u32.GetMessageW(ctypes.byref(msg), 0, 0, 0) > 0:
        u32.TranslateMessage(ctypes.byref(msg))
        u32.DispatchMessageW(ctypes.byref(msg))
    _popup_hwnd = None

def show_popup(data, x=0, y=0, source="", tokens=0):
    global _popup_hwnd
    _card["source"] = source
    _card["tokens"] = tokens
    if _popup_hwnd:
        u32.PostMessageW(_popup_hwnd, WM_CLOSE, 0, 0)
    _popup_ready.clear()
    threading.Thread(target=_popup_thread, args=(data,), daemon=True).start()
    _popup_ready.wait(3)

# ---------------- 触发：剪贴板监听（复制即翻译）----------------
WM_CLIPBOARDUPDATE = 0x031D
_busy = threading.Lock()
_last_text = {"value": "", "time": 0.0}

def _has_cjk(s):
    return any("\u4e00" <= ch <= "\u9fff" for ch in s)

def is_translatable(s):
    if not s or not (MIN_LEN <= len(s) <= MAX_LEN):
        return False
    # 只做英译中：含中文的内容不触发（避免复制中文时误弹卡片、白耗 tokens）
    if _has_cjk(s):
        return False
    # 必须含字母，且主要是文本（排除路径/代码大段）
    if not any(ch.isalpha() for ch in s):
        return False
    if "\n" in s and len(s) > 120:
        return False
    # 通用敏感信息检测：密钥/令牌/凭据/高熵串一律不翻译、不弹卡片
    if is_sensitive(s):
        return False
    return True

def handle_clipboard_text(text, x, y):
    if not _busy.acquire(blocking=False):
        return
    try:
        now = time.time()
        if text == _last_text["value"] and (now - _last_text["time"]) < 3.0:
            return
        _last_text["value"] = text; _last_text["time"] = now
        log("clipboard: " + redact(text))
        # 翻译结果也是中文时不重复弹（避免把译文再翻一次造成循环）
        try:
            entry, source, tokens = translate_entry(text)
            n = len(entry.get("senses") or [])
            log("entry: word=%s senses=%d source=%s tokens=%d summary=%s" % (
                redact(entry.get("word")), n, source, tokens,
                redact(entry.get("summary"))))
            show_popup(entry, source=source, tokens=tokens)
        except Exception as e:
            log("translate ERR: " + str(e))
            show_popup({"word": text.strip(),
                        "summary": "[翻译失败] " + str(e)[:80], "senses": []})
    finally:
        _busy.release()

# ---------------- 鼠标框选 -> 浮动「复制」按钮 ----------------
WH_MOUSE_LL = 14
WM_APP_SELECT = 0x8001
WM_MOUSEMOVE = 0x0200
_hook_handle = None
_drag = {"down": False, "x": 0, "y": 0}
_suppress_clip = {"v": False}
_sel_text = {"value": "", "x": 0, "y": 0}
_selbtn_hwnd = None

def _mouse_hook(nCode, wParam, lParam):
    """低级鼠标钩子：检测拖动选词，抬起后把坐标投递给消息窗口。必须极快返回。"""
    try:
        if nCode == HC_ACTION:
            info = ctypes.cast(lParam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
            if wParam == WM_LBUTTONDOWN:
                _drag["down"] = True
                _drag["x"], _drag["y"] = info.pt.x, info.pt.y
            elif wParam == WM_LBUTTONUP and _drag["down"]:
                _drag["down"] = False
                moved = abs(info.pt.x - _drag["x"]) + abs(info.pt.y - _drag["y"])
                if moved >= MIN_DRAG:
                    h = _msg_hwnd_holder.get("hwnd")
                    if h:
                        u32.PostMessageW(h, WM_APP_SELECT, info.pt.x, info.pt.y)
    except Exception:
        pass
    return u32.CallNextHookEx(None, nCode, wParam, lParam)

_mouse_hook_cb = HOOKPROC(_mouse_hook)

def _on_mouse_select(x, y):
    """抓取选区文本；能翻译则在选区旁弹浮动复制按钮。"""
    _suppress_clip["v"] = True
    try:
        time.sleep(0.05)
        sel = grab_selection()
    finally:
        time.sleep(0.15)
        _suppress_clip["v"] = False
    if not sel or not is_translatable(sel):
        return
    _sel_text["value"] = sel.strip()
    _sel_text["x"], _sel_text["y"] = x, y
    log("selection: " + redact(sel))
    show_sel_button(x, y)

def _selbtn_proc(hwnd, msg, wparam, lparam):
    if msg == WM_PAINT:
        ps = PAINTSTRUCT()
        u32.BeginPaint(hwnd, ctypes.byref(ps))
        hdc = ps.hdc
        rect = RECT()
        u32.GetClientRect(hwnd, ctypes.byref(rect))
        br = g32.CreateSolidBrush(0x1A73E8)
        u32.FillRect(hdc, ctypes.byref(rect), br)
        g32.DeleteObject(br)
        g32.SetBkMode(hdc, TRANSPARENT)
        g32.SetTextColor(hdc, 0xFFFFFF)
        f = _font(13, True)
        old = g32.SelectObject(hdc, f)
        tr = RECT(0, 0, rect.right, rect.bottom)
        u32.DrawTextW(hdc, c_wchar_p("复制并翻译"), -1, ctypes.byref(tr),
                      DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX)
        g32.SelectObject(hdc, old)
        g32.DeleteObject(f)
        u32.EndPaint(hwnd, ctypes.byref(ps))
        return 0
    if msg == WM_ERASEBKGND:
        return 1
    if msg == WM_LBUTTONDOWN_C:
        text = _sel_text["value"]
        # 先确认复制，抑制由此产生的剪贴板事件，避免重复翻译
        _suppress_clip["v"] = True
        try:
            _set_clipboard_text(text)
            time.sleep(0.12)
        finally:
            _suppress_clip["v"] = False
        u32.DestroyWindow(hwnd)
        if text:
            threading.Thread(target=handle_clipboard_text,
                             args=(text, 0, 0), daemon=True).start()
        return 0
    if msg == WM_TIMER:
        u32.KillTimer(hwnd, 1)
        u32.DestroyWindow(hwnd)
        return 0
    if msg == WM_DESTROY:
        u32.PostQuitMessage(0)
        return 0
    return u32.DefWindowProcW(hwnd, msg, wparam, lparam)

_selbtn_cb = WNDPROC(_selbtn_proc)
_selbtn_class = {"v": False}

def _selbtn_thread(x, y):
    global _selbtn_hwnd
    hinst = k32.GetModuleHandleW(None)
    if not _selbtn_class["v"]:
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = ctypes.cast(_selbtn_cb, c_void_p)
        wc.hInstance = hinst
        wc.lpszClassName = "ClipTranslateSelBtn"
        u32.RegisterClassExW(ctypes.byref(wc))
        _selbtn_class["v"] = True
    sw, sh = u32.GetSystemMetrics(0), u32.GetSystemMetrics(1)
    # 按钮文字为「复制并翻译」，需加宽窗口避免截断
    px = max(4, min(x + 12, sw - 128))
    py = max(4, min(y - 38, sh - 38))
    hwnd = u32.CreateWindowExW(
        WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_LAYERED | WS_EX_NOACTIVATE,
        "ClipTranslateSelBtn", "SelBtn", WS_POPUP,
        px, py, 124, 30, 0, 0, hinst, 0)
    if not hwnd:
        return
    rgn = g32.CreateRoundRectRgn(0, 0, 125, 31, 8, 8)
    if rgn:
        u32.SetWindowRgn(hwnd, rgn, True)
    u32.SetLayeredWindowAttributes(hwnd, 0, 245, LWA_ALPHA)
    u32.ShowWindow(hwnd, 5)
    u32.UpdateWindow(hwnd)
    _selbtn_hwnd = hwnd
    u32.SetTimer(hwnd, 1, 5000, 0)  # 5 秒不点自动消失
    log("selection button at %d,%d" % (px, py))
    msg = wintypes.MSG()
    while u32.GetMessageW(ctypes.byref(msg), 0, 0, 0) > 0:
        u32.TranslateMessage(ctypes.byref(msg))
        u32.DispatchMessageW(ctypes.byref(msg))
    _selbtn_hwnd = None

def show_sel_button(x, y):
    global _selbtn_hwnd
    if _selbtn_hwnd:
        u32.PostMessageW(_selbtn_hwnd, WM_CLOSE, 0, 0)
    threading.Thread(target=_selbtn_thread, args=(x, y), daemon=True).start()
    time.sleep(0.25)

# 隐藏消息窗口，用于接收剪贴板更新通知
MSGWND_CLASS = "ClipTranslateMsg"
_msg_hwnd_holder = {}

def _msg_wndproc(hwnd, msg, wparam, lparam):
    if msg == WM_CLIPBOARDUPDATE:
        if _suppress_clip["v"]:
            return 0
        text = _get_clipboard_text()
        if is_translatable(text):
            pt = POINT()
            u32.GetCursorPos(ctypes.byref(pt))
            threading.Thread(target=handle_clipboard_text,
                             args=(text.strip(), pt.x, pt.y), daemon=True).start()
        return 0
    if msg == WM_APP_SELECT:
        threading.Thread(target=_on_mouse_select,
                         args=(wparam, lparam), daemon=True).start()
        return 0
    if msg == WM_DESTROY:
        u32.PostQuitMessage(0)
        return 0
    return u32.DefWindowProcW(hwnd, msg, wparam, lparam)

_msg_cb = WNDPROC(_msg_wndproc)

def main():
    global _hook_handle, ALLOW_CACHE_WRITE
    ALLOW_CACHE_WRITE = False  # 运行时严格只读：复制/框选的内容绝不写入词库
    log("=== ClipTranslate start (read-only cache mode) ===")
    hinst = k32.GetModuleHandleW(None)
    wc = WNDCLASSEXW()
    wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
    wc.lpfnWndProc = ctypes.cast(_msg_cb, c_void_p)
    wc.hInstance = hinst
    wc.lpszClassName = MSGWND_CLASS
    u32.RegisterClassExW(ctypes.byref(wc))
    hwnd = u32.CreateWindowExW(0, MSGWND_CLASS, "ClipTranslate", 0,
                               0, 0, 0, 0, None, None, hinst, None)
    if not hwnd:
        log("msg window failed: " + str(ctypes.get_last_error()))
        return
    if not u32.AddClipboardFormatListener(hwnd):
        log("AddClipboardFormatListener failed: " + str(ctypes.get_last_error()))
        return
    _msg_hwnd_holder["hwnd"] = hwnd
    log("clipboard listener installed, hwnd=" + str(hwnd))
    # 安装低级鼠标钩子：框选文字后弹浮动复制按钮
    _hook_handle = u32.SetWindowsHookExW(
        WH_MOUSE_LL, ctypes.cast(_mouse_hook_cb, c_void_p), hinst, 0)
    log("mouse hook installed: " + str(bool(_hook_handle)))
    msg = wintypes.MSG()
    while u32.GetMessageW(ctypes.byref(msg), 0, 0, 0) > 0:
        u32.TranslateMessage(ctypes.byref(msg))
        u32.DispatchMessageW(ctypes.byref(msg))
    if _hook_handle:
        u32.UnhookWindowsHookEx(_hook_handle)
    u32.RemoveClipboardFormatListener(hwnd)
    log("=== ClipTranslate exit ===")

if __name__ == "__main__":
    main()
