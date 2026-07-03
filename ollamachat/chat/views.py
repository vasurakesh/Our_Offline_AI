
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.models import User
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.views.decorators.http import require_POST
from django.views.decorators.csrf import csrf_exempt
import json
from .models import ChatSession, Message
import requests as req
import re

def login_view(request):
    if request.user.is_authenticated:
        return redirect('index')
    error = None
    if request.method == 'POST':
        username = request.POST.get('username')
        password = request.POST.get('password')
        user = authenticate(request, username=username, password=password)
        if user:
            login(request, user)
            return redirect('index')
        error = 'Invalid username or password.'
    return render(request, 'chat/login.html', {'error': error})


def register_view(request):
    if request.user.is_authenticated:
        return redirect('index')
    error = None
    if request.method == 'POST':
        username = request.POST.get('username')
        password = request.POST.get('password')
        password2 = request.POST.get('password2')
        if password != password2:
            error = 'Passwords do not match.'
        elif User.objects.filter(username=username).exists():
            error = 'Username already taken.'
        else:
            user = User.objects.create_user(username=username, password=password)
            login(request, user)
            return redirect('index')
    return render(request, 'chat/register.html', {'error': error})


def logout_view(request):
    logout(request)
    return redirect('login')


@login_required
def index(request):
    sessions = ChatSession.objects.filter(user=request.user)
    # Create a default session if none exists
    active_session = sessions.first()
    if not active_session:
        active_session = ChatSession.objects.create(user=request.user, title='New Chat')
    messages = active_session.messages.all()
    return render(request, 'chat/index.html', {
        'sessions': sessions,
        'active_session': active_session,
        'messages': messages,
    })


@login_required
def new_session(request):
    session = ChatSession.objects.create(user=request.user, title='New Chat')
    return redirect('load_session', session_id=session.id)


@login_required
def load_session(request, session_id):
    session = get_object_or_404(ChatSession, id=session_id, user=request.user)
    sessions = ChatSession.objects.filter(user=request.user)
    messages = session.messages.all()
    return render(request, 'chat/index.html', {
        'sessions': sessions,
        'active_session': session,
        'messages': messages,
    })


@login_required
@require_POST
def delete_session(request, session_id):
    session = get_object_or_404(ChatSession, id=session_id, user=request.user)
    session.delete()
    return redirect('index')


@login_required
@require_POST
def rename_session(request, session_id):
    session = get_object_or_404(ChatSession, id=session_id, user=request.user)
    data = json.loads(request.body)
    session.title = data.get('title', 'New Chat')[:200]
    session.save()
    return JsonResponse({'status': 'ok', 'title': session.title})


@login_required
def get_models(request):
    try:
        response = req.get('http://localhost:11434/api/tags', timeout=5)
        data = response.json()
        models = [model['name'] for model in data.get('models', [])]
        return JsonResponse({'models': models})
    except Exception as e:
        return JsonResponse({'models': [], 'error': str(e)})


import os
from django.views.decorators.csrf import csrf_exempt
from .file_extractor import extract_text_from_file

@login_required
@require_POST
def upload_attachment(request):
    """Handle file upload, extract text, return to frontend"""
    if 'file' not in request.FILES:
        return JsonResponse({'error': 'No file provided'}, status=400)

    uploaded_file = request.FILES['file']
    filename = uploaded_file.name
    file_size = uploaded_file.size

    # 20MB limit
    if file_size > 20 * 1024 * 1024:
        return JsonResponse({'error': 'File too large. Maximum size is 20MB.'}, status=400)

    # Extract text
    extracted_text, error = extract_text_from_file(uploaded_file, filename)

    if error == "image":
        return JsonResponse({
            'success': True,
            'filename': filename,
            'type': 'image',
            'content': None,
            'preview': f'[Image: {filename}]'
        })

    if error:
        return JsonResponse({'error': error}, status=400)

    if not extracted_text or not extracted_text.strip():
        return JsonResponse({'error': 'No text content could be extracted from this file.'}, status=400)

    # Truncate if too long (keep first 8000 chars to stay within model context)
    MAX_CHARS = 8000
    truncated = False
    if len(extracted_text) > MAX_CHARS:
        extracted_text = extracted_text[:MAX_CHARS]
        truncated = True

    return JsonResponse({
        'success': True,
        'filename': filename,
        'type': 'text',
        'content': extracted_text,
        'char_count': len(extracted_text),
        'truncated': truncated,
        'preview': extracted_text[:200] + '...' if len(extracted_text) > 200 else extracted_text
    })


import os
import json
import uuid
import requests as req
from django.http import FileResponse, Http404
from django.conf import settings
from .file_generator import generate_pptx, generate_docx, generate_pdf, sanitize_filename

OLLAMA_GENERATE_URL = "http://localhost:11434/api/chat"

@login_required
@require_POST
def generate_file(request):
    """
    Receives context + file_type, asks Ollama to structure content,
    generates the file, returns download URL.
    """
    data = json.loads(request.body)
    context   = data.get('context', '').strip()
    file_type = data.get('file_type', 'pptx').lower()
    model     = data.get('model', 'mistral:7b-instruct-q4_0')

    if not context:
        return JsonResponse({'error': 'No context provided'}, status=400)

    # ── Ask Ollama to structure the content as JSON ───────
    if file_type == 'pptx':
        system_prompt = """You are a presentation content creator.
The user will give you a topic or context.
You must respond ONLY with valid JSON in this exact format, no other text:
{
  "title": "Presentation Title",
  "slides": [
    {
      "title": "Slide Title",
      "content": ["bullet point 1", "bullet point 2", "bullet point 3"],
      "notes": "optional speaker notes"
    }
  ]
}
Generate 6 to 10 slides. Each slide should have 3 to 6 bullet points.
Respond with JSON only."""

    elif file_type == 'docx':
        system_prompt = """You are a professional document writer.
The user will give you a topic or context.
You must respond ONLY with valid JSON in this exact format, no other text:
{
  "title": "Document Title",
  "sections": [
    {
      "heading": "Section Heading",
      "content": "Section content as a paragraph or text."
    }
  ]
}
Generate 4 to 8 sections with detailed content for each.
Respond with JSON only."""

    elif file_type == 'pdf':
        system_prompt = """You are a professional report writer.
The user will give you a topic or context.
You must respond ONLY with valid JSON in this exact format, no other text:
{
  "title": "Report Title",
  "sections": [
    {
      "heading": "Section Heading",
      "content": "Detailed section content as paragraph text."
    }
  ]
}
Generate 4 to 8 well-written sections.
Respond with JSON only."""

    else:
        return JsonResponse({'error': f'Unsupported file type: {file_type}'}, status=400)

    try:
        # Call Ollama with non-streaming for structured JSON response
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user",   "content": context}
            ],
            "stream": False
        }
        response = req.post(OLLAMA_GENERATE_URL, json=payload, timeout=180)
        response.raise_for_status()
        result = response.json()
        raw_content = result['message']['content']

        # Strip markdown code fences if present
        raw_content = re.sub(r'^```json\s*', '', raw_content.strip())
        raw_content = re.sub(r'^```\s*',     '', raw_content.strip())
        raw_content = re.sub(r'\s*```$',     '', raw_content.strip())

        structured = json.loads(raw_content)

    except json.JSONDecodeError as e:
        return JsonResponse({
            'error': f'AI returned invalid JSON. Try again or use a different model. Detail: {str(e)}'
        }, status=500)
    except Exception as e:
        return JsonResponse({'error': f'Ollama error: {str(e)}'}, status=500)

    # ── Generate the file ────────────────────────────────
    try:
        media_root = settings.MEDIA_ROOT
        gen_dir = os.path.join(media_root, 'generated')
        os.makedirs(gen_dir, exist_ok=True)

        file_title = structured.get('title', 'Generated Document')
        safe_name  = sanitize_filename(file_title)
        unique_id  = uuid.uuid4().hex[:8]
        filename   = f"{safe_name}_{unique_id}.{file_type}"
        output_path = os.path.join(gen_dir, filename)

        if file_type == 'pptx':
            generate_pptx(file_title, structured.get('slides', []), output_path)
        elif file_type == 'docx':
            generate_docx(file_title, structured.get('sections', []), output_path)
        elif file_type == 'pdf':
            generate_pdf(file_title, structured.get('sections', []), output_path)

        download_url = f"/media/generated/{filename}"

        return JsonResponse({
            'success':      True,
            'title':        file_title,
            'file_type':    file_type,
            'download_url': download_url,
            'filename':     filename
        })

    except Exception as e:
        return JsonResponse({'error': f'File generation error: {str(e)}'}, status=500)




