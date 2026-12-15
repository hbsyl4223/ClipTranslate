# -*- coding: utf-8 -*-
"""批量预热离线词库：用云智助手额度把常用词翻成词典卡片，写入 dict_cache.db。
- 每批 8 个词一次请求（省 token）
- 失败自动拆单条重试
- 支持断点续跑（跳过已缓存）
- 进度写 warm_progress.log
"""
import json
import os
import sys
import time
import urllib.request

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)
import clip_translate as ct

CFG = ct._load_cfg()
URL = CFG["url"]
KEY = CFG["api_key"]
MODEL = CFG["model"]
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/58.0.3029.110 Safari/537.36")
# 可通过命令行参数指定词表：python warm_dict.py words_v2.txt
_WORD = sys.argv[1] if len(sys.argv) > 1 else "words_clean.txt"
WORDLIST = os.path.join(BASE_DIR, _WORD)
# 不同词表用不同进度日志，避免混淆
PROGRESS = os.path.join(BASE_DIR, "warm_progress_v2.log" if _WORD != "words_clean.txt"
                        else "warm_progress.log")
BATCH = 8
SLEEP = 0.3
MAX_FAIL = 40

BATCH_PROMPT = (
    "You are a bilingual dictionary. For EACH English word in the input list, produce one "
    "dictionary entry in Simplified Chinese. Output ONLY a JSON array (no markdown, no fence), "
    "one object per word in input order, each object exactly like:\n"
    '{"word":"<word>","phonetic":{"uk":"/IPA/","us":"/IPA/"},'
    '"summary":"<1-2 句中文概述>","senses":[{"pos":"<词性中文>","pos_en":"<n/v/adj>",'
    '"def":"<中文释义>","note":"","collocations":[{"en":"<英文搭配>","zh":"<中文>"}],'
    '"examples":[{"en":"<英文例句>","zh":"<中文译文>"}]}]}\n'
    "Rules: 1-2 senses per word; 1 collocation + 1 example per sense; keep every field short; "
    "always give IPA for English words."
)


def wlog(msg):
    line = time.strftime("%H:%M:%S") + " " + msg
    try:
        with open(PROGRESS, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def request_body(words, sys_prompt, payload_text):
    return {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": payload_text},
        ],
        "max_tokens": 3000, "temperature": 0.2, "stream": False,
        "thinking": {"type": "disabled"},
    }


def post(body, timeout=120):
    """返回 (content, total_tokens)。"""
    req = urllib.request.Request(
        URL, data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + KEY,
                 "User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        obj = json.loads(r.read().decode("utf-8"))
    try:
        total = int((obj.get("usage") or {}).get("total_tokens") or 0)
    except Exception:
        total = 0
    return obj["choices"][0]["message"]["content"].strip(), total


def parse_array(raw):
    s = raw.strip()
    if "```" in s:
        parts = s.split("```")
        s = parts[1] if len(parts) >= 3 else parts[-1]
        if s.strip()[:4].lower() == "json":
            s = s.strip()[4:]
    i, j = s.find("["), s.rfind("]")
    if i < 0 or j <= i:
        raise ValueError("no array")
    s = s[i:j + 1]
    for bad, good in ((",}", "}"), (",]", "]")):
        s = s.replace(bad, good)
    return json.loads(s)


def save_entry(word, data, gen_tokens=0):
    if not isinstance(data, dict):
        return False
    if not isinstance(data.get("senses"), list) or not data["senses"]:
        return False
    data.setdefault("word", word)
    data.setdefault("summary", "")
    data.setdefault("phonetic", {})
    if gen_tokens:
        data["_gen_tokens"] = int(gen_tokens)
    ct.cache_put(word, data)
    return True


def warm_batch(words):
    """返回成功写入的词数。"""
    body = request_body(words, BATCH_PROMPT,
                        "Words: " + ", ".join(words))
    raw, batch_tokens = post(body)
    arr = parse_array(raw)
    got = {}
    for item in arr:
        if isinstance(item, dict) and item.get("word"):
            got[str(item["word"]).strip().lower()] = item
    per = max(1, round(batch_tokens / max(1, len(words)))) if batch_tokens else 0
    ok = 0
    miss = []
    for w in words:
        if w in got and save_entry(w, got[w], per):
            ok += 1
        else:
            miss.append(w)
    # 缺失/失败的词拆单条重试
    for w in miss:
        try:
            time.sleep(0.2)
            raw1, t1 = post(request_body([w], ct.SYS_PROMPT, w), timeout=90)
            d = ct._extract_json(raw1)
            if save_entry(w, d, t1):
                ok += 1
        except Exception:
            pass
    return ok


def main():
    words = [w.strip().lower() for w in open(WORDLIST, encoding="utf-8")
             if w.strip()]
    if not KEY or not MODEL:
        wlog("ERR: llm_config.json 缺少 api_key / model")
        return
    todo = [w for w in words if not ct.cache_get(w)]
    wlog("=== warm start: 词表 %d, 待处理 %d, 已有 %d ===" %
         (len(words), len(todo), len(words) - len(todo)))
    t0 = time.time()
    done = 0
    fails = 0
    i = 0
    while i < len(todo):
        batch = todo[i:i + BATCH]
        try:
            ok = warm_batch(batch)
        except Exception as e:
            ok = 0
            wlog("batch ERR: " + str(e)[:80])
            fails += 1
            if fails > MAX_FAIL:
                wlog("连续失败过多，停止")
                break
        done += ok
        i += len(batch)
        if i % 40 < BATCH:
            el = time.time() - t0
            rate = done / el * 60 if el > 0 else 0
            wlog("进度 %d/%d 成功=%d 失败批=%d 缓存总数=%d %.1f 词/分" %
                 (i, len(todo), done, fails, ct.cache_count(), rate))
        time.sleep(SLEEP)
    wlog("=== warm done: 处理 %d, 成功 %d, 缓存总数 %d, 用时 %.1f 分 ===" %
         (len(todo), done, ct.cache_count(), (time.time() - t0) / 60))


if __name__ == "__main__":
    main()
