# Agent-Pilot

Local FastAPI project for a Feishu hackathon agent: Feishu IM messages trigger an agent run that cleans chat context, calls Doubao, creates Feishu Docs and Feishu Slides through cloud OpenAPI calls, generates rehearsal notes, and streams progress to a small dashboard.

## Current Mode

- Real local Feishu entrypoint: official `lark-oapi` Python SDK WebSocket long connection.
- Bot-first integration: IM receive/send, Docs create, Slides create/update all use the app bot tenant token.
- FastAPI remains the local dashboard/API server. It does not need a public URL when `FEISHU_ENABLE_WS_LISTENER=true`.
- Slides are created through Feishu cloud APIs. The project does not generate local `.pptx` files and does not upload local XML/PPT templates.

## Quick Start

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Fill `.env` with your real values:

```bash
APP_MOCK_MODE=false
FEISHU_APP_ID=cli_xxx
FEISHU_APP_SECRET=xxx
FEISHU_BOT_NAME=你的机器人名称
FEISHU_WEB_BASE_URL=https://你的租户.feishu.cn
DOUBAO_API_KEY=xxx
DOUBAO_MODEL=ep-你的自定义模型ID
```

`FEISHU_API_BASE_URL` must stay as `https://open.feishu.cn`. Do not put your tenant document domain there. Your tenant domain, such as `https://bytedance.larkoffice.com`, belongs in `FEISHU_WEB_BASE_URL`.

Then start locally:

```bash
uvicorn app.main:create_app --factory --reload
```

Open `http://127.0.0.1:8000/`. Send a private message to the bot, or mention the bot in a group. The run detail page is `http://127.0.0.1:8000/dashboard/runs/<run_id>`.

## Feishu Console Checklist

You already completed the key event setup. The app still needs these scopes enabled and published:

- Bot capability enabled and bot added to the test chat.
- Event subscription mode set to long connection / WebSocket.
- Event `im.message.receive_v1` subscribed.
- IM scopes: `im:message`, `im:message:readonly`, `im:chat:read`.
- Docx scopes: `docx:document`, `docx:document:create`, `docx:document:write` or the console-recommended equivalents.
- Slides scopes: `slides:presentation:create`, `slides:presentation:update`, `slides:presentation:write_only`.
- Permission scope: `docs:permission.member:create` so bot-created Docs/Slides can grant the source chat view access.
- App visibility includes your test account and test group.

If Feishu returns permission errors, copy the missing scope from the error, enable it in the developer console, then publish the app again.

## What The Dashboard Is For

The dashboard is not the product UI. It is a judge/demo control panel that shows one agent run:

- timeline and current step
- generated Doc and Slides links
- structured planner outputs
- failures and retry actions
- regenerate a doc section or slide page

Your real user interaction is still Feishu IM. The dashboard is there so you can see what the agent is doing while the Feishu desktop/mobile chat remains the main interface.

## Mock Mode

`APP_MOCK_MODE=true` means "do not call real Feishu APIs." It uses fake chat messages and fake artifact URLs so you can test the agent pipeline without credentials.

For your actual Feishu app, keep:

```bash
APP_MOCK_MODE=false
FEISHU_ENABLE_WS_LISTENER=true
FEISHU_BOT_FIRST=true
```
