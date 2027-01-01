# PythonAnywhere 部署指引（手机端操作版）

## 1. 注册
- 打开 pythonanywhere.com → **Sign up** → 用邮箱注册 Beginner（免费）账号
- 去邮箱点验证链接

## 2. 克隆代码
- 登录后进入 **Consoles** 标签页 → 打开一个 **Bash console**
- 执行：
  ```bash
  git clone https://github.com/yyc9494740/mocircle-py.git
  ```

## 3. 配置 Web App
- **Web** 标签页 → **Add a new web app** → Next
- Python 版本选最新的 3.x；框架随便选（比如 Flask），完成后改配置
- 在 web app 配置页设置：
  - **Code source directory**: `/home/<你的用户名>/mocircle-py`
  - **WSGI configuration file**: `/home/<你的用户名>/mocircle-py/wsgi.py`
  - **Static files**: 留空（应用自己伺服静态文件）
- **环境变量**（如果配置页有 Environment variables 区）：添加 `PI_API_KEY` = 你的 Server API Key
  - 如果没有这个区：Files 标签页 → 在 home 目录新建文件 `pi_key.txt`，内容只放 API Key 一行（应用会自动读它）

## 4. 上线
- 点 **Reload <你的用户名>.pythonanywhere.com**
- 打开 `https://<你的用户名>.pythonanywhere.com` 确认页面显示「墨圈」

## 验证清单
- 首页加载 ✅
- `/api/config` 返回 JSON ✅
- `/api/net-check` 应显示 `piApiReachable: true`（英国机房可达 Pi API）
- 然后就能在 Pi Browser 里真机测试登录和打赏了
