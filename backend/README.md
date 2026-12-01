# Copsit Backend

FastAPI backend for the Copsit Oracle DBA Assistant.

## Setup

1. Create virtual environment:
```bash
python3 -m venv venv
source venv/bin/activate
```

2. Install dependencies:
```bash
pip install -r requirements.txt
```

3. Set up environment variables:
```bash
cp .env.example .env
# Edit .env and add your Anthropic API key
```

4. Run the server:
```bash
python main.py
# or
uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

## API Endpoints

### GET /
Health check endpoint

### GET /health  
Detailed health status

### POST /analyze
Submit queries to Claude with optional RAG context

**Request:**
```json
{
  "query": "How do I optimize Oracle queries?",
  "rag_context": [
    {
      "source_pdf": "/path/to/doc.pdf",
      "page": 42,
      "content": "Relevant Oracle documentation text..."
    }
  ]
}
```

**Response:**
```json
{
  "response": "Claude's response with Oracle DBA advice..."
}
```

## Configuration

- `ANTHROPIC_API_KEY`: Required Anthropic API key
- Server runs on `localhost:8000` by default
- Uses Claude 3 Haiku model for responses