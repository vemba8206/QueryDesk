"""Hybrid retrieval from explicitly selected, completed documents."""
from collections import defaultdict
from dataclasses import dataclass
from fastapi import HTTPException
from config import settings
from database import admin
from services.chunker import estimate_tokens
from services.embeddings import embed_query

@dataclass
class Source:
    source_id: str
    chunk_id: str
    document_id: str
    filename: str
    content: str
    page_number: int | None
    slide_number: int | None
    section_title: str | None
    score: float
    metadata: dict

def reciprocal_rank_fusion(vector: list[dict], keyword: list[dict], k: int = 60) -> list[dict]:
    scores = defaultdict(float); rows = {}
    for ranking in (vector, keyword):
        for rank, row in enumerate(ranking, 1):
            identifier = str(row['chunk_id'])
            scores[identifier] += 1 / (k + rank)
            rows[identifier] = row
    return [{**rows[key], 'fusion_score': score} for key, score in sorted(scores.items(), key=lambda item: (-item[1], item[0]))]

def select_sources(candidates: list[dict], limit: int, token_budget: int) -> list[Source]:
    selected = []; used = 0
    for row in candidates:
        text = row['content'].strip()
        if not text or any(text == s.content or (len(text) > 100 and text in s.content) for s in selected): continue
        tokens = estimate_tokens(text)
        if used + tokens > token_budget: continue
        selected.append(Source(f'S{len(selected)+1}', str(row['chunk_id']), str(row['document_id']), row['filename'], text,
            row.get('page_number'), row.get('slide_number'), row.get('section_title'), float(row['fusion_score']), row.get('metadata') or {}))
        used += tokens
        if len(selected) >= limit: break
    return selected

def retrieve(query: str, document_ids: list[str]) -> list[Source]:
    if not document_ids: raise HTTPException(422, 'Select at least one document')
    vector = embed_query(query)
    params = {'p_document_ids': document_ids, 'p_embedding': vector, 'p_model': settings.gemini_embedding_model, 'p_limit': settings.vector_top_k}
    dense = admin().rpc('search_workspace_vectors', params).execute().data or []
    sparse = []
    if settings.keyword_search_enabled:
        sparse = admin().rpc('search_workspace_keywords', {'p_document_ids': document_ids, 'p_query': query, 'p_model': settings.gemini_embedding_model, 'p_limit': settings.keyword_top_k}).execute().data or []
    fused = reciprocal_rank_fusion(dense, sparse, settings.rrf_k)
    return select_sources(fused, settings.final_top_k, settings.max_context_tokens)

def context_for(sources: list[Source]) -> str:
    return '\n\n'.join(f"Source ID: {s.source_id}\nDocument: {s.filename}\nPage: {s.page_number or 'n/a'}\nSlide: {s.slide_number or 'n/a'}\nSection: {s.section_title or 'n/a'}\nContent:\n{s.content}" for s in sources)

def citation_data(sources: list[Source]) -> list[dict]:
    return [{'source_id': s.source_id, 'document_id': s.document_id, 'document_filename': s.filename, 'chunk_id': s.chunk_id,
             'page_number': s.page_number, 'slide_number': s.slide_number, 'section_title': s.section_title,
             'excerpt': s.content[:500], 'rank_score': s.score} for s in sources]
