import json
import httpx
import asyncio
from channels.generic.websocket import AsyncWebsocketConsumer
from channels.db import database_sync_to_async
from .models import ChatSession, Message

OLLAMA_URL      = "http://localhost:11434/api/chat"
OLLAMA_TAGS_URL = "http://localhost:11434/api/tags"


class ChatConsumer(AsyncWebsocketConsumer):

    async def connect(self):
        if not self.scope['user'].is_authenticated:
            await self.close()
            return
        self.session_id     = self.scope['url_route']['kwargs']['session_id']
        self.user           = self.scope['user']
        self.stop_signal    = False
        self.stream_task    = None  # holds the running stream task
        await self.accept()
        await self.send(text_data=json.dumps({
            "type": "connected",
            "message": "Connected"
        }))

    async def disconnect(self, close_code):
        self.stop_signal = True
        if self.stream_task and not self.stream_task.done():
            self.stream_task.cancel()

    async def receive(self, text_data):
        data = json.loads(text_data)

        # ── Stop signal ──────────────────────────────────
        if data.get('type') == 'stop':
            self.stop_signal = True
            # Cancel the running stream task immediately
            if self.stream_task and not self.stream_task.done():
                self.stream_task.cancel()
            return

        user_message = data.get('message', '').strip()
        model_name   = data.get('model', '').strip()
        attachment   = data.get('attachment', None)

        if not user_message and not attachment:
            return

        # Reset for new message
        self.stop_signal = False
        self.stream_task = None

        # Build prompt
        display_message = user_message
        prompt_message  = user_message

        if attachment:
            filename     = attachment.get('filename', 'file')
            file_content = attachment.get('content', '')
            if file_content:
                prompt_message = (
                    f"I have uploaded a file named '{filename}'.\n\n"
                    f"Content:\n```\n{file_content}\n```\n\n"
                    f"My request: {user_message}" if user_message
                    else
                    f"I have uploaded a file named '{filename}'.\n\n"
                    f"Content:\n```\n{file_content}\n```\n\n"
                    f"Please analyze and summarize this file."
                )
                display_message = f"📎 {filename}\n{user_message}" if user_message else f"📎 {filename}"

        if not prompt_message:
            return

        # Validate model
        valid, available_models = await self.validate_model(model_name)
        if not valid:
            await self.send(text_data=json.dumps({
                "type": "error",
                "content": (
                    f"Model '{model_name}' is not installed.\n\n"
                    f"Available models:\n" +
                    "\n".join(f"• {m}" for m in available_models)
                )
            }))
            return

        # Save user message
        await self.save_message(
            'user',
            display_message,
            attachment_name=attachment.get('filename') if attachment else None
        )
        await self.auto_title(display_message)

        # Notify frontend
        await self.send(text_data=json.dumps({
            "type": "thinking",
            "model": model_name
        }))

        # Load history
        history = await self.get_history()
        if history and history[-1]['role'] == 'user':
            history[-1]['content'] = prompt_message

        # Run stream as a cancellable asyncio Task
        try:
            self.stream_task = asyncio.ensure_future(
                self.stream_from_ollama(history, model_name)
            )
            full_response = await self.stream_task

            # Normal completion
            await self.send(text_data=json.dumps({"type": "done"}))
            if full_response.strip():
                await self.save_message('assistant', full_response)

        except asyncio.CancelledError:
            # Task was cancelled by stop button
            partial = getattr(self, '_partial_response', '')
            await self.send(text_data=json.dumps({
                "type": "stopped"
            }))
            if partial.strip():
                await self.save_message('assistant', partial)
            self._partial_response = ''

        except httpx.ConnectError:
            await self.send(text_data=json.dumps({
                "type": "error",
                "content": "Cannot connect to Ollama.\nRun: sudo systemctl start ollama"
            }))
        except httpx.TimeoutException:
            await self.send(text_data=json.dumps({
                "type": "error",
                "content": "Ollama timed out. Try a simpler prompt or smaller model."
            }))
        except Exception as e:
            await self.send(text_data=json.dumps({
                "type": "error",
                "content": f"Error: {str(e)}"
            }))

    async def stream_from_ollama(self, history, model_name):
        payload = {
            "model":    model_name,
            "messages": history,
            "stream":   True,
            "options": {
                "num_predict": -1,
                "temperature": 0.7,
            }
        }
        self._partial_response = ""

        timeout = httpx.Timeout(
            connect=10.0,
            read=300.0,
            write=30.0,
            pool=10.0
        )

        async with httpx.AsyncClient(timeout=timeout) as client:
            async with client.stream(
                "POST",
                OLLAMA_URL,
                json=payload,
                headers={"Content-Type": "application/json"}
            ) as resp:

                if resp.status_code != 200:
                    body = await resp.aread()
                    raise Exception(
                        f"Ollama returned HTTP {resp.status_code}: {body.decode()}"
                    )

                async for line in resp.aiter_lines():
                    # asyncio.CancelledError will fire here when task is cancelled
                    # This breaks out of the loop AND closes the httpx connection
                    await asyncio.sleep(0)  # yield to event loop — allows cancellation

                    line = line.strip()
                    if not line:
                        continue

                    try:
                        chunk = json.loads(line)

                        if chunk.get("error"):
                            raise Exception(chunk["error"])

                        token = chunk.get("message", {}).get("content", "")

                        if token:
                            self._partial_response += token
                            await self.send(text_data=json.dumps({
                                "type":    "token",
                                "content": token
                            }))

                        if chunk.get("done", False):
                            break

                    except json.JSONDecodeError:
                        continue

        return self._partial_response

    async def validate_model(self, model_name):
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                resp      = await client.get(OLLAMA_TAGS_URL)
                data      = resp.json()
                available = [m['name'] for m in data.get('models', [])]
                return (model_name in available, available)
        except Exception:
            return (True, [])

    @database_sync_to_async
    def save_message(self, role, content, attachment_name=None):
        session = ChatSession.objects.get(id=self.session_id, user=self.user)
        Message.objects.create(
            session         = session,
            role            = role,
            content         = content,
            attachment_name = attachment_name
        )

    @database_sync_to_async
    def get_history(self):
        session = ChatSession.objects.get(id=self.session_id, user=self.user)
        return [
            {"role": msg.role, "content": msg.content}
            for msg in session.messages.all()
        ]

    @database_sync_to_async
    def auto_title(self, first_message):
        session = ChatSession.objects.get(id=self.session_id, user=self.user)
        if session.title == 'New Chat':
            clean         = first_message.replace('📎', '').strip()
            session.title = clean[:40] + ('...' if len(clean) > 40 else '')
            session.save()
