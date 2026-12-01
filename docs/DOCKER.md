# 容器配方

平台预检只接受带允许扩展名的 UTF-8 文本文件，无扩展名的 `Dockerfile` 会被拒绝，因此配方以文档形式保存；复制下面的内容存为 `Dockerfile` 即可构建。

```dockerfile
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

# poppler-utils: fallback PDF text extraction
# fonts-noto-cjk: CJK glyphs for DOCX -> PDF preview
RUN apt-get update && apt-get install -y --no-install-recommends \
        poppler-utils fonts-noto-cjk \
    && rm -rf /var/lib/apt/lists/*

# Optional but recommended: renders bilingual.docx to PDF/PNG previews.
# Comment out to keep the image small; the skill then reports preview as unavailable.
RUN apt-get update && apt-get install -y --no-install-recommends \
        libreoffice-writer-nogui \
    && rm -rf /var/lib/apt/lists/* || true

COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

# The evaluator installs the skill at /skills/weekly-skill; keep the same layout here.
COPY . /skills/weekly-skill
WORKDIR /app

# No long-running entrypoint: the agent invokes scripts/pt.py per case.
ENTRYPOINT ["python3", "/skills/weekly-skill/scripts/pt.py"]
CMD ["doctor"]
```
