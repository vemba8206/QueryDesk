import math
import random
import time
from google import genai
from google.genai import errors, types
from config import settings

class EmbeddingError(RuntimeError):
    def __init__(self, message: str, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable

def validate_vector(values: list[float], dimensions: int) -> list[float]:
    if len(values) != dimensions or not all(math.isfinite(v) for v in values):
        raise EmbeddingError(f'Expected {dimensions} finite embedding values, got {len(values)}')
    if settings.gemini_embedding_model == 'gemini-embedding-001' and dimensions != 3072:
        norm = math.sqrt(sum(v * v for v in values))
        if norm == 0: raise EmbeddingError('Embedding vector has zero length')
        return [v / norm for v in values]
    return values

def _embed(texts: list[str], task_type: str) -> list[list[float]]:
    if not settings.gemini_api_key: raise EmbeddingError('GEMINI_API_KEY is missing')
    client = genai.Client(api_key=settings.gemini_api_key, http_options=types.HttpOptions(timeout=30000))
    for attempt in range(4):
        try:
            response = client.models.embed_content(model=settings.gemini_embedding_model, contents=texts,
                config=types.EmbedContentConfig(task_type=task_type, output_dimensionality=settings.embedding_dimensions))
            vectors = [validate_vector(list(e.values or []), settings.embedding_dimensions) for e in response.embeddings or []]
            if len(vectors) != len(texts): raise EmbeddingError('Embedding response count mismatch')
            return vectors
        except EmbeddingError: raise
        except errors.ClientError as exc:
            code = getattr(exc, 'code', None)
            if code != 429 or attempt == 3:
                hint = ('check model name, API key, and permissions' if code in (400, 401, 403, 404)
                        else 'check Gemini quota and retry later' if code == 429 else 'inspect backend logs')
                raise EmbeddingError(f'Gemini embedding HTTP {code}: {hint}', retryable=code == 429) from exc
            time.sleep(min(8, 2 ** attempt + random.random()))
        except errors.ServerError as exc:
            if attempt == 3: raise EmbeddingError(f'Gemini embedding HTTP {getattr(exc, "code", 500)} after retries', retryable=True) from exc
            time.sleep(min(8, 2 ** attempt + random.random()))
        except ValueError as exc:
            raise EmbeddingError('Embedding SDK rejected its configuration; inspect backend logs') from exc
        except Exception as exc:
            raise EmbeddingError(f'Embedding request failed ({type(exc).__name__}); inspect backend logs', retryable=True) from exc
    raise EmbeddingError('Embedding request failed')

def embed_documents(texts: list[str]) -> list[list[float]]:
    result = []
    for start in range(0, len(texts), settings.embedding_batch_size):
        result.extend(_embed(texts[start:start + settings.embedding_batch_size], 'RETRIEVAL_DOCUMENT'))
    return result

def embed_document(text: str) -> list[float]:
    return embed_documents([text])[0]

def embed_query(text: str) -> list[float]:
    return _embed([text], 'RETRIEVAL_QUERY')[0]
