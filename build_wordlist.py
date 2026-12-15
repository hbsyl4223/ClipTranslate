# -*- coding: utf-8 -*-
"""合并高质量词表 -> words_v2.txt（按词频优先，去重，清洗噪声）。"""
import os, re, sqlite3

BASE = os.path.dirname(os.path.abspath(__file__))
SOURCES = ["google20k.txt", "popular.txt", "words_clean.txt"]
OUT = os.path.join(BASE, "words_v2.txt")
DB = os.path.join(BASE, "dict_cache.db")

# 只保留纯小写字母 2-24 位
OK = re.compile(r"^[a-z]{2,24}$")
# 明确无查询价值的噪声词（缩写碎片、\mathsf 之类）
BLOCK = {"www", "http", "https", "com", "org", "net", "gif", "jpg", "png",
         "php", "asp", "html", "xml", "utf", "aaa", "bbb", "ccc", "xxxxxxxx"}
# 英语功能词/虚词：查词典价值低，纯耗 token，跳过
STOP = set("""the of and to in for is on that by this with you it not or be are from at as
your all have new an was we will can his they i has more her one would about which when
who will there their what if out up into no than them could other some time these two
would make like him into has been who which then now only its over such our how may its
take most also did many before must through back years where much your way well down
should because each just those people mr how too little state good very make world still
own see men work long get here between both life being under never day same another know
while last might us great old year off come since against go came right used take three
my but do he am were me any so pm click find price home page free but do search site web
online first services service contact news use information help view business need can will
just about into than then them its our such more most some only also over per via etc
yes no ok okay hey wow oh ah um well now here there what when where who whom why how
whether shall ought maybe perhaps indeed yeah perhaps really quite rather almost enough
several few many much more less least own same such other another both either neither
every each all any some none one two three four five ten hundred thousand first last next
please thanks thank sorry hello hi goodbye bye there their they them he him she her it its
we us our i me my you your yours""".split())

seen = set()
ordered = []
for name in SOURCES:
    p = os.path.join(BASE, name)
    if not os.path.exists(p):
        continue
    n = 0
    for line in open(p, encoding="utf-8", errors="ignore"):
        w = line.strip().lower()
        if not OK.match(w) or w in BLOCK or w in STOP or w in seen:
            continue
        seen.add(w)
        ordered.append(w)
        n += 1
    print("%-18s +%d" % (name, n))

with open(OUT, "w", encoding="utf-8") as f:
    f.write("\n".join(ordered) + "\n")
print("总词数:", len(ordered), "->", OUT)

con = sqlite3.connect(DB)
have = {r[0] for r in con.execute("select word from entries")}
con.close()
new = [w for w in ordered if w not in have]
print("已缓存:", len(have), " 新增待处理:", len(new))
print("前 30 个新词:", new[:30])
