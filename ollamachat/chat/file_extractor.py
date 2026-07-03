import os
import mimetypes


def extract_text_from_file(file_obj, filename):
    """
    Extract text content from uploaded file.
    Supports: PDF, DOCX, TXT, CSV, and common code/text files.
    Returns (extracted_text, error_message)
    """
    ext = os.path.splitext(filename)[1].lower()
    
    try:
        # --- Plain text files ---
        text_extensions = [
            '.txt', '.csv', '.md', '.json', '.xml', '.yaml', '.yml',
            '.html', '.htm', '.css', '.js', '.ts', '.py', '.java',
            '.c', '.cpp', '.h', '.cs', '.php', '.rb', '.go', '.rs',
            '.sh', '.bat', '.sql', '.log', '.ini', '.cfg', '.conf',
            '.env', '.toml'
        ]
        if ext in text_extensions:
            content = file_obj.read()
            try:
                return content.decode('utf-8'), None
            except UnicodeDecodeError:
                return content.decode('latin-1'), None

        # --- PDF ---
        elif ext == '.pdf':
            import fitz  # pymupdf
            file_obj.seek(0)
            pdf_bytes = file_obj.read()
            doc = fitz.open(stream=pdf_bytes, filetype="pdf")
            text = ""
            for page_num, page in enumerate(doc):
                text += f"\n--- Page {page_num + 1} ---\n"
                text += page.get_text()
            doc.close()
            if not text.strip():
                return None, "PDF appears to be scanned/image-based with no extractable text."
            return text, None

        # --- DOCX ---
        elif ext == '.docx':
            from docx import Document
            import io
            file_obj.seek(0)
            doc = Document(io.BytesIO(file_obj.read()))
            text = "\n".join([para.text for para in doc.paragraphs if para.text.strip()])
            # Also extract tables
            for table in doc.tables:
                for row in table.rows:
                    row_text = " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
                    if row_text:
                        text += "\n" + row_text
            return text, None

        # --- Images ---
        elif ext in ['.jpg', '.jpeg', '.png', '.gif', '.bmp', '.webp']:
            return None, "image"  # special flag for image handling

        else:
            return None, f"Unsupported file type: {ext}. Supported: PDF, DOCX, TXT, CSV, and code files."

    except Exception as e:
        return None, f"Error reading file: {str(e)}"
