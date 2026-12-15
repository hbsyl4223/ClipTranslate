# 发布到 GitHub（两种情形）

## 发布结构建议（两个版本）

- **仓库代码**：用 Lite 版内容（不含 `dict_cache.db`），保持仓库体积小、无个人数据。
- **Releases 附件**：把 `ClipTranslate-Lite.zip` 和 `ClipTranslate-Full.zip` 作为 Release 资产上传，用户按需下载。Full 版自带约 3 万词离线词库，开箱秒开。

这样既符合开源规范（代码干净），又方便普通用户一键拿到可用版本。

## 情形一：命令行 git（推荐）

### 1. 准备（本机已装 git 的情况）
打开 Git Bash，进入分享包目录：

```bash
cd /path/to/ClipTranslate-Share
git init
git add .
git commit -m "Initial commit: ClipTranslate"
```

> `.gitignore` 已排除 `llm_config.json`、`dict_cache.db` 和日志，不会把密钥和词库缓存传上去。

### 2. 在 GitHub 网页上建仓库
1. 打开 https://github.com/new
2. Repository name 填 `ClipTranslate`（或你想要的名字）
3. 选 **Public**（开源）或 **Private**（仅自己/指定人可见）
4. **不要**勾选 “Initialize this repository with a README”（本地已有）
5. 点 Create repository

### 3. 推送
网页创建后会显示仓库地址，复制后执行（把 `<你的用户名>` 换成实际用户名）：

```bash
git remote add origin https://github.com/<你的用户名>/ClipTranslate.git
git branch -M main
git push -u origin main
```

若提示登录，用 GitHub 账号密码/令牌认证（现在通常用 Personal Access Token 而非密码）。

### 4. 以后更新
```bash
git add .
git commit -m "更新说明"
git push
```

---

## 情形二：不想装 git，用网页上传

1. 打开 https://github.com/new 建仓库（步骤同上）。
2. 进入仓库页，点 **Add file → Upload files**。
3. 把分享包里的文件**全部拖进去**（`.gitignore`、`LICENSE`、`README.md`、`.py`、`.bat`、`.json.example`、`words_v2.txt`）。
4. **注意**：不要上传 `llm_config.json`（含密钥）和 `dict_cache.db`（词库缓存，很大）。
5. 填 Commit message，点 Commit changes。

---

## 情形三：只想发给朋友，不公开

直接把 `ClipTranslate-分享包.zip` 通过微信/QQ/邮件发送即可。对方解压后按 `README.md` 的双击 `一键安装.bat`，填自己的 API Key 就能用。

---

## 发布前检查清单

- [ ] 分享包里**没有** `llm_config.json`（只有 `.example`）
- [ ] 分享包里**没有** `dict_cache.db`（体积大且是个人积累）
- [ ] 没有日志、`.pyc`、`__pycache__`
- [ ] README 里说明依赖 Python 3.8+ 和如何填 Key
- [ ] `.gitignore` 内容正确

## 可选：把词库缓存也一起分享

若想让别人拿到就自带离线词库（省他们的额度）：
- 把 `dict_cache.db` 复制进分享包（当前约几十 MB 且持续增长），
- 此时**必须**仍排除 `llm_config.json`，
- 并在 README 里说明缓存可以删除重建。
